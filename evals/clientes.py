"""Clientes MCP y A2A mínimos para las evals (B2-06).

Cada cliente da al modelo las herramientas tal y como las vería un agente real:
  - MCP: `tools/list` del servidor (nombre, descripción, inputSchema) y las instrucciones de `initialize`.
  - A2A: una herramienta por skill de la tarjeta de agente, con el esquema de entrada publicado.
Las llamadas van con el User-Agent del monitor: en el embudo cuentan como pruebas, no como tráfico real.
"""
import json
import time
import urllib.error
import urllib.request

APP = "https://app.puntoseguro.com"
UA = "puntoseguro-monitor/1.0 eval (+https://github.com/jbetes81/puntoseguro-agent-monitor)"
CLIENTE = "puntoseguro-monitor-eval"


def _post(url, cuerpo, cabeceras=None, timeout=60):
    h = {"User-Agent": UA, "Content-Type": "application/json"}
    h.update(cabeceras or {})
    req = urllib.request.Request(url, data=json.dumps(cuerpo).encode("utf-8"), headers=h, method="POST")
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, dict(r.headers), r.read().decode("utf-8", "replace"), int((time.time() - t0) * 1000)
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers or {}), e.read().decode("utf-8", "replace"), int((time.time() - t0) * 1000)


def _get_json(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def leer_sse_o_json(texto):
    """El servidor MCP (Streamable HTTP, sin sesión) contesta JSON o un flujo SSE con un solo mensaje."""
    t = texto.strip()
    if t.startswith("{"):
        return json.loads(t)
    datos = [ln[5:].strip() for ln in t.splitlines() if ln.startswith("data:")]
    for d in reversed(datos):
        try:
            j = json.loads(d)
            if isinstance(j, dict) and ("result" in j or "error" in j):
                return j
        except ValueError:
            continue
    raise ValueError("respuesta MCP ilegible: %s" % t[:160])


class ClienteMCP:
    nombre = "mcp"

    def __init__(self, url=APP + "/mcp"):
        self.url = url
        self.n = 0
        self.instrucciones = ""
        self.herramientas = []

    def _rpc(self, metodo, params):
        self.n += 1
        st, _, b, ms = _post(self.url, {"jsonrpc": "2.0", "id": self.n, "method": metodo, "params": params},
                             {"Accept": "application/json, text/event-stream"})
        if st != 200:
            raise RuntimeError("MCP %s: HTTP %s %s" % (metodo, st, b[:160]))
        return leer_sse_o_json(b), ms

    def preparar(self):
        j, _ = self._rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                        "clientInfo": {"name": CLIENTE, "version": "1.0"}})
        self.instrucciones = (j.get("result") or {}).get("instructions") or ""
        j, _ = self._rpc("tools/list", {})
        self.herramientas = [
            {"name": t["name"], "description": t.get("description", ""),
             "input_schema": t.get("inputSchema") or {"type": "object", "properties": {}}}
            for t in (j.get("result") or {}).get("tools", [])
        ]
        return self

    def llamar(self, nombre, argumentos):
        j, ms = self._rpc("tools/call", {"name": nombre, "arguments": argumentos or {}})
        if "error" in j:
            return {"error": True, "texto": json.dumps(j["error"], ensure_ascii=False), "ms": ms}
        res = j.get("result") or {}
        textos = [c.get("text", "") for c in res.get("content", []) if c.get("type") == "text"]
        return {"error": bool(res.get("isError")), "texto": "\n".join(textos), "ms": ms}


class ClienteA2A:
    nombre = "a2a"

    def __init__(self, base=APP, pausa=3.2):
        self.base = base
        self.pausa = pausa  # 20 peticiones por minuto por IP
        self.instrucciones = ""
        self.herramientas = []
        self._ultima = 0.0

    def preparar(self):
        card = _get_json(self.base + "/.well-known/agent-card.json")
        self.instrucciones = card.get("description", "")
        for s in card.get("skills", []):
            try:
                esq = _get_json("%s/a2a/schemas/%s.input.json" % (self.base, s["id"]))
            except Exception:
                esq = {"type": "object"}
            esq = {k: v for k, v in esq.items() if k not in ("$schema", "$id")}
            self.herramientas.append({"name": s["id"], "description": s.get("description", ""), "input_schema": esq})
        return self

    def llamar(self, nombre, argumentos):
        espera = self.pausa - (time.time() - self._ultima)
        if espera > 0:
            time.sleep(espera)
        self._ultima = time.time()
        msg = {"messageId": "eval-%d" % int(time.time() * 1000), "role": "ROLE_USER",
               "metadata": {"client": CLIENTE},
               "parts": [{"data": {"skill": nombre, "input": argumentos or {}}}]}
        st, _, b, ms = _post(self.base + "/a2a", {"jsonrpc": "2.0", "id": "eval", "method": "SendMessage",
                                                  "params": {"message": msg}}, {"A2A-Version": "1.0"})
        try:
            j = json.loads(b)
        except ValueError:
            return {"error": True, "texto": "HTTP %s %s" % (st, b[:200]), "ms": ms}
        if "error" in j:
            return {"error": True, "texto": json.dumps(j["error"], ensure_ascii=False), "ms": ms}
        partes = (j.get("result") or {}).get("message", {}).get("parts", [])
        out = []
        for p in partes:
            if "text" in p:
                out.append(p["text"])
            elif "data" in p:
                out.append(json.dumps(p["data"], ensure_ascii=False))
        datos = next((p["data"] for p in partes if isinstance(p.get("data"), dict)), {})
        return {"error": datos.get("status") not in (None, "ok"), "texto": "\n".join(out), "ms": ms}
