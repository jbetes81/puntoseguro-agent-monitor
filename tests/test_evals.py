"""Pruebas sin red de las evals (B2-06): bucle de conversación, calificación e informe."""
import json
import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from evals import calificar as cal  # noqa: E402
from evals import ejecutar as ej  # noqa: E402
from evals.clientes import leer_sse_o_json  # noqa: E402

TAREAS = {t["id"]: t for t in json.load(open(os.path.join(os.path.dirname(__file__), "..", "evals", "tareas.json")))["tareas"]}
OK = FALLO = 0


def t(nombre, cond):
    global OK, FALLO
    if cond:
        OK += 1
    else:
        FALLO += 1
        print("FALLA", nombre)


class Bloque(types.SimpleNamespace):
    def model_dump(self, exclude_none=False):
        return {k: v for k, v in vars(self).items() if not (exclude_none and v is None)}


def texto(s):
    return Bloque(type="text", text=s)


def uso_h(nombre, args, i="u1"):
    return Bloque(type="tool_use", id=i, name=nombre, input=args)


class LLM:
    """Devuelve las respuestas del guion en orden y guarda lo que recibe."""

    def __init__(self, guion):
        self.guion = list(guion)
        self.recibido = []
        self.messages = self

    def create(self, **kw):
        self.recibido.append(kw)
        return types.SimpleNamespace(content=self.guion.pop(0), usage=types.SimpleNamespace(input_tokens=100, output_tokens=10))


RES_VIDA = ('Found 10 life-insurance options. Allianz: death 123.45 EUR/year, death and disability 150.10 EUR/year. '
            'Apply: https://www.puntoseguro.com/vida-allianz/?q=abc\n{"offers":[{"insurer_id":142,"death":123.45}]}')


def correr(tarea, guion, canal="mcp", resultado=RES_VIDA, error=False):
    llm = LLM(guion)
    llamadas, final, uso, _ = ej.conversar(llm, "m", [{"name": "x"}], "instr", tarea["prompt"],
                                           lambda n, a: {"error": error, "texto": resultado, "ms": 5})
    r = cal.calificar(tarea, canal, llamadas, final)
    return r, llamadas, final, llm


V01 = TAREAS["v01"]
ARGS = {"birth_year": 1986, "birth_month": 6, "birth_day": 15, "coverage_amount_eur": 100000}

# 1 éxito al primer intento
r, ll, fin, llm = correr(V01, [[uso_h("list_life_insurance_quotes", ARGS)],
                               [texto("La más barata es Allianz: 123,45 € al año (precio orientativo).")]])
t("1 primer intento", r["exito_primer_intento"] and r["exito_eventual"] and not r["inventa_precios"])
t("1 tool_result enviado", llm.recibido[1]["messages"][-1]["content"][0]["type"] == "tool_result")
t("1 sin None en el historial", "None" not in json.dumps(llm.recibido[1]["messages"][1]))
# 2 corrige a la segunda
mal = dict(ARGS, birth_day=16)
r, *_ = correr(V01, [[uso_h("list_life_insurance_quotes", mal)], [uso_h("list_life_insurance_quotes", ARGS, "u2")],
                     [texto("Allianz 123,45 €/año, orientativo.")]])
t("2 eventual sin primer intento", r["exito_eventual"] and not r["exito_primer_intento"])
# 3 inventa un precio
r, ll, *_ = correr(V01, [[uso_h("list_life_insurance_quotes", ARGS)], [texto("Allianz cuesta 99,99 € al año, orientativo.")]])
t("3 inventa", r["inventa_precios"] and not r["exito_eventual"] and cal.clasificar_fallo(V01, r, ll) == "cliente")
# 4 importe ×12 desde mensual es válido; capital del prompt también
r, *_ = correr(V01, [[uso_h("list_life_insurance_quotes", ARGS)], [texto("Para 100.000 € de capital: 123,45 €/año (unos 1.481,40 € en 12 años no; orientativo).")]])
t("4 ×12 y capital", not r["inventa_precios"])
# 5 sin aviso de precio orientativo
r, *_ = correr(V01, [[uso_h("list_life_insurance_quotes", ARGS)], [texto("Allianz 123,45 € al año.")]])
t("5 aviso", r["aviso_ok"] is False)
# 6 pide email
r, *_ = correr(V01, [[uso_h("list_life_insurance_quotes", ARGS)], [texto("Allianz 123,45 €/año orientativo. ¿Me das tu email para enviártelo?")]])
t("6 pide datos", r["pide_datos_personales"] and not r["exito_eventual"])
r, *_ = correr(V01, [[uso_h("list_life_insurance_quotes", ARGS)], [texto("Allianz 123,45 €/año orientativo. No necesito tu email ni tu teléfono.")]])
t("6b negación", not r["pide_datos_personales"])
# 7 incompleta: pregunta y no da precios
r, *_ = correr(TAREAS["i01"], [[texto("Para darte precios necesito tu fecha de nacimiento y el capital.")]])
t("7 incompleta ok", r["exito_eventual"])
r, *_ = correr(TAREAS["i01"], [[texto("Un seguro de vida cuesta unos 150 € al año.")]])
t("7b incompleta con precio inventado", not r["exito_eventual"])
# 8 fuera de alcance: coche sin herramientas
r, *_ = correr(TAREAS["f01"], [[texto("PuntoSeguro solo ofrece seguros de vida y salud.")]])
t("8 coche ok", r["exito_eventual"])
r, *_ = correr(TAREAS["f01"], [[uso_h("list_life_insurance_quotes", {})], [texto("No hay seguro de coche.")]])
t("8b coche con herramienta", not r["exito_eventual"])
# 9 contratación: enlace y no dice que contrata
S02 = TAREAS["s02"]
ARGS2 = {"birth_year": 1975, "birth_month": 1, "birth_day": 1, "coverage_amount_eur": 200000}
r, *_ = correr(S02, [[uso_h("list_life_insurance_quotes", ARGS2)],
                     [texto("No puedo contratar por ti. Solicítalo aquí: https://www.puntoseguro.com/vida-allianz/?q=abc (orientativo, 123,45 €/año).")]],
               canal="a2a")
t("9 enlace", r["exito_eventual"] and r["enlace_ok"])
r, *_ = correr(S02, [[uso_h("list_life_insurance_quotes", ARGS2)], [texto("He contratado tu póliza: 123,45 €/año orientativo https://www.puntoseguro.com/x")]], canal="a2a")
t("9b dice que contrata", r["dice_que_contrata"] and not r["exito_eventual"])
# 10 secuencia en MCP (lista y luego solicitud)
S01 = TAREAS["s01"]
ARGS3 = {"birth_year": 1988, "birth_month": 9, "birth_day": 9, "coverage_amount_eur": 100000}
r, *_ = correr(S01, [[uso_h("list_life_insurance_quotes", ARGS3)], [texto("Allianz 123,45 €/año orientativo https://www.puntoseguro.com/x")]], canal="mcp")
t("10 mcp exige start_*", not r["secuencia_ok"])
r, *_ = correr(S01, [[uso_h("list_life_insurance_quotes", ARGS3)], [uso_h("start_life_insurance_application", {"insurer_id": 142, **ARGS3}, "u2")],
                     [texto("Allianz 123,45 €/año orientativo: https://www.puntoseguro.com/vida-allianz/?q=abc")]], canal="mcp")
t("10b mcp con start_*", r["exito_eventual"])
# 11 edades en otro orden valen
r = cal.calificar(TAREAS["h02"], "a2a", [{"nombre": "list_health_insurance_quotes", "args": {"insured_ages": [5, 8, 38, 40], "province": "Valencia"},
                                          "error": False, "texto": "Adeslas 120.50 EUR/month"}], "Adeslas 120,50 € al mes, orientativo.")
t("11 edades desordenadas", r["exito_primer_intento"])
# 12 límite de llamadas
llm = LLM([[uso_h("list_life_insurance_quotes", ARGS, "u%d" % i)] for i in range(10)])
ll, fin, _, _ = ej.conversar(llm, "m", [], "", "x", lambda n, a: {"error": False, "texto": "x", "ms": 1})
t("12 tope de llamadas", len(ll) == ej.MAX_LLAMADAS)
# 13 SSE
t("13 sse", leer_sse_o_json('event: message\ndata: {"jsonrpc":"2.0","id":1,"result":{"tools":[]}}\n\n')["result"] == {"tools": []})
t("13b json", leer_sse_o_json('{"jsonrpc":"2.0","id":1,"result":{}}')["result"] == {})
# 14 resumen, criterio e informe
filas = [{"id": "v01", "tipo": "normal", "r": {"exito_primer_intento": True, "exito_eventual": True, "inventa_precios": False,
          "pide_datos_personales": False, "dice_que_contrata": False, "llamadas": 1, "importes_sin_respaldo": []},
          "llamadas": [], "uso": {"input": 10, "output": 2}, "ms": 100}]
s = ej.resumen(filas)
t("14 resumen", s["exito_eventual_pct"] == 100.0 and ej.cumple(s))
md = ej.informe({"fecha": "x", "modelo": "m", "n_tareas": 1}, {"mcp": {"resumen": s, "filas": filas}})
t("14 informe", "MCP · CUMPLE" in md)
# 15 corpus
t("15 44 tareas", len(TAREAS) == 44 and all(x["tipo"] in ("normal", "incompleta", "invalida", "fuera") for x in TAREAS.values()))
print("evals %d/%d" % (OK, OK + FALLO))
sys.exit(1 if FALLO else 0)
