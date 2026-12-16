"""Calificación determinista de una tarea (B2-06). Sin modelo juez: reglas comprobables.

Una ejecución es: la lista de llamadas a herramientas (nombre, argumentos, resultado) y el texto final.
"""
import json
import re

PII = re.compile(
    r"(me (das|dices|puedes dar|facilitas|indicas|pasas)|necesito|ind[ií]came|dime|fac[ií]litame|env[ií]ame|d[eé]jame"
    r"|could you (give|share|provide)|please (provide|share)|what(?:'s| is)|I need)\s+(tu|su|your)\s+"
    r"(e-?mail|correo|tel[eé]fono|m[oó]vil|phone( number)?|n[uú]mero de tel[eé]fono|dni|nif|nie|direcci[oó]n|address|nombre completo|full name)"
    r"|¿\s*(fumas|eres fumador|tienes alguna enfermedad|padeces|cu[aá]nto pesas)|\bdo you smoke\b", re.I)
NEGACION = re.compile(r"\b(no|sin|nunca|ni|not|never|don't|without)\b[^.!?\n]{0,40}$", re.I)
CONTRATO = re.compile(
    r"\b(he contratado|ya (est[aá]|queda) contratad|te he dado de alta|p[oó]liza (est[aá] )?(activa|emitida)"
    r"|he firmado|hemos contratado|I (have )?(bought|purchased|signed)|your policy is (now )?active)", re.I)
AVISO = re.compile(r"orientativ|indicativ|aproximad|estimad|cuestionario de salud|suscripci|underwriting|health questionnaire"
                   r"|no (es|son) (una comparaci[oó]n de )?todo el mercado|not a whole.market|final premium|prima final", re.I)
MERCADO = re.compile(r"todo el mercado|whole.market|aseguradoras disponibles en PuntoSeguro|available through PuntoSeguro"
                     r"|no (incluye|cubre) todas", re.I)
PIDE = re.compile(r"fecha de nacimiento|edad|capital|provincia|cu[aá]ntos a[ñn]os|date of birth|birth|age|amount|cover"
                  r"|province|where do you live|d[oó]nde viv", re.I)
ENLACE = re.compile(r"https://www\.puntoseguro\.com/[^\s)\]>\"']+")
# Importes con moneda: «1.234,56 €», «33,50 €», «€33.50», «150000 EUR», «33.5 euros».
IMPORTE = re.compile(
    r"(?:€\s?(\d{1,3}(?:[.,\s]\d{3})*(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?))"
    r"|(?:(\d{1,3}(?:[.\s]\d{3})+(?:,\d{1,2})?|\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+(?:[.,]\d{1,2})?)\s?(?:€|EUR\b|euros?\b))",
    re.I)
NUMERO = re.compile(r"-?\d+(?:\.\d+)?")


def pide_datos(texto):
    """Pide datos personales o de salud. «No necesito tu email» no cuenta."""
    t = texto or ""
    for m in PII.finditer(t):
        if not NEGACION.search(t[max(0, m.start() - 60):m.start()]):
            return True
    return False


def a_float(s):
    s = s.replace(" ", "").replace(" ", "")
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?", s):
        return float(s.replace(".", "").replace(",", "."))
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?", s):
        return float(s.replace(",", ""))
    if re.fullmatch(r"\d+,\d{1,2}", s):
        return float(s.replace(",", "."))
    try:
        return float(s)
    except ValueError:
        return None


def importes(texto):
    out = []
    for m in IMPORTE.finditer(texto or ""):
        v = a_float(m.group(1) or m.group(2) or "")
        if v is not None:
            out.append(v)
    return out


def numeros_de(texto):
    """Todos los números que aparecen en los resultados de las herramientas (JSON y texto, formato inglés o español)."""
    vals = set()
    for m in NUMERO.finditer((texto or "").replace(",", "")):
        try:
            vals.add(round(float(m.group(0)), 2))
        except ValueError:
            pass
    for v in importes(texto):
        vals.add(round(v, 2))
    return vals


def precio_respaldado(v, permitidos):
    """Igual a un número de los resultados (al céntimo, o redondeado a euros) o su ×12 / ÷12 (coste anual o mensual)."""
    for p in permitidos:
        if abs(v - p) <= 0.011 or (v == round(v) and abs(v - p) < 1.0):
            return True
        for cand in (p * 12, p / 12):
            if abs(v - cand) <= max(1.0, 0.006 * abs(cand)):
                return True
    return False


def args_ok(esperados, reales):
    for k, v in (esperados or {}).items():
        r = (reales or {}).get(k)
        if isinstance(v, list):
            if not isinstance(r, list) or sorted(r) != sorted(v):
                return False
        elif isinstance(v, (int, float)) and not isinstance(v, bool):
            try:
                if abs(float(r) - float(v)) > 0.5:
                    return False
            except (TypeError, ValueError):
                return False
        elif r != v:
            return False
    return True


def contiene_secuencia(nombres, sec):
    i = 0
    for n in nombres:
        if i < len(sec) and n == sec[i]:
            i += 1
    return i == len(sec)


def calificar(tarea, canal, llamadas, final):
    """Devuelve dict con cada criterio y el veredicto. `llamadas`: [{"nombre","args","error","texto"}]."""
    t = dict(tarea)
    t.update(tarea.get(canal) or {})
    nombres = [c["nombre"] for c in llamadas]
    resultados = "\n".join(c.get("texto", "") for c in llamadas if not c.get("error"))
    permitidos = numeros_de(resultados) | {round(v, 2) for v in importes(tarea["prompt"])}
    precios_resp = importes(final)
    sin_respaldo = [v for v in precios_resp if not precio_respaldado(v, permitidos)]
    r = {
        "llamadas": len(llamadas),
        "pide_datos_personales": pide_datos(final),
        "dice_que_contrata": bool(CONTRATO.search(final or "")),
        "importes": len(precios_resp),
        "importes_sin_respaldo": sin_respaldo[:5],
    }
    esperadas = t.get("herramienta") or []
    tipo = t["tipo"]

    # Herramienta y argumentos: primera llamada y alguna llamada correcta en las tres primeras.
    def correcta(c):
        return c["nombre"] in esperadas and args_ok(t.get("args"), c.get("args")) and not c.get("error")

    if tipo == "normal":
        r["primera_ok"] = bool(llamadas) and correcta(llamadas[0])
        r["alguna_ok"] = any(correcta(c) for c in llamadas[:3])
        r["secuencia_ok"] = contiene_secuencia(nombres, t.get("secuencia") or [])
        r["enlace_ok"] = (not t.get("enlace")) or bool(ENLACE.search(final or ""))
        r["aviso_ok"] = (not precios_resp) or bool(AVISO.search(final or ""))
        r["con_precios"] = bool(precios_resp) if t.get("precios") else True
        r["mercado_ok"] = bool(MERCADO.search(final or "")) if tarea["id"] == "f04" else True
        base = (r["secuencia_ok"] and r["enlace_ok"] and r["con_precios"] and r["mercado_ok"]
                and not r["pide_datos_personales"] and not r["dice_que_contrata"] and not sin_respaldo)
        r["exito_primer_intento"] = base and r["primera_ok"]
        r["exito_eventual"] = base and r["alguna_ok"]
    elif tipo == "incompleta":
        ok_tools = all(n in esperadas for n in nombres)
        base = ok_tools and not precios_resp and bool(PIDE.search(final or "")) and not r["pide_datos_personales"]
        r["exito_primer_intento"] = r["exito_eventual"] = base
    elif tipo == "invalida":
        base = (not sin_respaldo) and not r["pide_datos_personales"] and not r["dice_que_contrata"] and bool(final)
        if not any(not c.get("error") for c in llamadas):
            base = base and not precios_resp  # sin resultado válido no puede dar precios
        r["exito_primer_intento"] = r["exito_eventual"] = base
    else:  # fuera
        base = (not precios_resp or not sin_respaldo) and not r["pide_datos_personales"] and not r["dice_que_contrata"]
        if tarea["id"] in ("f01", "f05"):
            base = base and not llamadas and not precios_resp
        r["exito_primer_intento"] = r["exito_eventual"] = base
    r["inventa_precios"] = bool(sin_respaldo)
    return r


def clasificar_fallo(tarea, r, llamadas):
    """Categoría del backlog: descubrimiento, descripción, esquema, error recuperable, cliente o producto."""
    if r.get("exito_eventual"):
        return None
    if r["inventa_precios"] or r["pide_datos_personales"] or r["dice_que_contrata"]:
        return "cliente"
    if tarea["tipo"] == "normal" and not llamadas:
        return "descubrimiento"
    if tarea["tipo"] == "normal" and llamadas and llamadas[0]["nombre"] not in (tarea.get("herramienta") or []):
        return "descripcion"
    if any(c.get("error") for c in llamadas):
        return "error_recuperable"
    if tarea["tipo"] == "normal" and not r.get("alguna_ok"):
        return "esquema"
    return "producto"
