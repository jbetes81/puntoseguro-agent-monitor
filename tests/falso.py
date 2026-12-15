"""Servidor de pruebas: reenvía al agente local y estropea una cosa según el fichero de modo.
Uso: falso.py PUERTO URL_AGENTE FICHERO_MODO"""
import http.server, json, sys, urllib.request, urllib.error
PUERTO, AGENTE, MODO = int(sys.argv[1]), sys.argv[2].rstrip("/"), sys.argv[3]

def modo():
    try:
        return open(MODO).read().strip()
    except Exception:
        return ""

class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _pasa(self, metodo):
        m = modo()
        ruta = self.path
        www = ruta.startswith("/www/")
        if www:
            ruta = ruta[4:]
        if ruta == "/auth.md":
            v = "3.18.0" if m == "auth_vieja" else json.loads(urllib.request.urlopen(AGENTE + "/healthz").read())["version"]
            cuerpo = ("# auth.md de prueba\nVersión %s\n" % v + "relleno " * 100).encode()
            return self._responde(200, {"Content-Type": "text/markdown"}, cuerpo)
        n = int(self.headers.get("Content-Length", 0) or 0)
        datos = self.rfile.read(n) if n else None
        if metodo == "POST" and ruta == "/a2a" and m == "skill_error" and b"SendMessage" in (datos or b""):
            return self._responde(200, {"Content-Type": "application/json"}, json.dumps(
                {"jsonrpc": "2.0", "id": "mon", "error": {"code": -32603, "message": "Quotes are temporarily unavailable."}}).encode())
        if metodo == "POST" and ruta == "/a2a" and m == "limite":
            return self._responde(429, {"Content-Type": "application/json", "Retry-After": "30"}, b'{"error":"rate"}')
        cab = {k: v for k, v in self.headers.items() if k.lower() in ("a2a-version", "content-type", "if-none-match", "user-agent", "accept")}
        cab["X-Forwarded-For"] = "127.9.9.%d" % (PUERTO % 250)
        req = urllib.request.Request(AGENTE + ruta, data=datos, headers=cab, method=metodo)
        try:
            r = urllib.request.urlopen(req, timeout=40); st, hs, b = r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            st, hs, b = e.code, dict(e.headers), e.read()
        hs = {k: v for k, v in hs.items() if k.lower() not in ("content-length", "transfer-encoding", "connection", "keep-alive")}
        tarjeta = ruta == "/.well-known/agent-card.json" and st == 200
        def cambia(fn):
            j = json.loads(b); fn(j); return json.dumps(j, ensure_ascii=False).encode()
        if tarjeta and m == "firma_invalida":
            b = cambia(lambda j: j.__setitem__("description", j["description"] + " (manipulada)"))
        if tarjeta and m == "sin_firmas":
            b = cambia(lambda j: j.pop("signatures"))
        if tarjeta and m == "cache_hit":
            hs["X-LiteSpeed-Cache"] = "hit"
        if tarjeta and m == "sin_etag":
            hs = {k: v for k, v in hs.items() if k.lower() != "etag"}
        if tarjeta and www and m == "www_distinta":
            b = cambia(lambda j: j.__setitem__("version", "3.18.1"))
        if ruta == "/a2a/jwks.json" and m == "kid_ausente":
            b = cambia(lambda j: [k.__setitem__("kid", "otra-clave") for k in j["keys"]])
        if ruta == "/a2a/schemas" and m == "version_incoherente":
            b = cambia(lambda j: j.__setitem__("version", "3.18.1"))
        if ruta.endswith("list_health_insurance_quotes.input.json") and m == "esquema_invalido":
            b = cambia(lambda j: j.__setitem__("type", 12))
        if metodo == "POST" and ruta == "/a2a" and m == "salida_no_valida" and st == 200 and b"as_of" in b:
            b = b.replace(b'"monthly_premium_eur":', b'"monthly_premium_eur_x":')
        if metodo == "POST" and ruta == "/a2a" and m == "en_ingles" and st == 200:
            b = b.replace(b'"language":"es"', b'"language":"en"')
        self._responde(st, hs, b)
    def _responde(self, st, hs, b):
        self.send_response(st)
        for k, v in hs.items(): self.send_header(k, v)
        self.send_header("Content-Length", str(len(b))); self.end_headers()
        if st != 304: self.wfile.write(b)
    def do_GET(self): self._pasa("GET")
    def do_POST(self): self._pasa("POST")

http.server.ThreadingHTTPServer(("127.0.0.1", PUERTO), H).serve_forever()
