"""La cuenta de OpenRouter: llave, saldo y lo que ahorras dictando con Dilo.

Lo usan la ventana de ajustes (pestaña «Mi cuenta») y Dilo, que revisa el saldo
de vez en cuando para avisar en la bandeja antes de que se acabe. Quedarse sin
saldo fue la causa de 12 de los dictados fallidos del 2/12, y avisaba solo
cuando ya era tarde: al fallar.

Dos endpoints, los dos con la llave normal (no hace falta una de gestión):

  GET /api/v1/credits  -> {"total_credits": 30, "total_usage": 23.59}
                          Saldo de TODA la cuenta: lo comparten otras apps.
  GET /api/v1/key      -> {"label": "sk-or-v1-384...8dd", "usage": 4.49, ...}
                          Datos de esta llave. Sirve para comprobar que es
                          válida antes de guardarla.

Ninguna función lanza: devuelven {"error": "..."} con el motivo en español,
porque quien las llama es una interfaz o un hilo de fondo.
"""

from __future__ import annotations

import math
from datetime import date

import httpx

BASE = "https://openrouter.ai/api/v1"
# Precio de referencia de una herramienta de dictado por suscripción. No se
# nombra en la interfaz (ver docs/04-reglas-diseno.md, sección 7).
SUSCRIPCION_USD_MES = 15.0
# Por debajo de esto, Dilo avisa en la bandeja.
UMBRAL_AVISO_USD = 3.0


def pista(llave: str) -> str:
    """La llave enmascarada: principio y final, nunca entera."""
    llave = (llave or "").strip()
    if not llave:
        return ""
    if len(llave) <= 16:
        return llave[:4] + "…"
    return f"{llave[:12]}…{llave[-3:]}"


def _get(ruta: str, llave: str, timeout: float = 8.0) -> dict:
    if not llave:
        return {"error": "No hay llave de OpenRouter conectada."}
    try:
        r = httpx.get(f"{BASE}{ruta}", timeout=timeout,
                      headers={"Authorization": f"Bearer {llave}"})
    except httpx.TimeoutException:
        return {"error": "OpenRouter tardó demasiado en responder."}
    except httpx.HTTPError:
        return {"error": "No hay conexión con OpenRouter."}
    if r.status_code in (401, 403):
        return {"error": "OpenRouter no reconoce esta llave.", "invalida": True}
    if r.status_code >= 400:
        return {"error": f"OpenRouter respondió con un error ({r.status_code})."}
    try:
        return r.json().get("data") or {}
    except ValueError:
        return {"error": "OpenRouter devolvió algo que no entiendo."}


def saldo(llave: str) -> dict:
    """{"cargado", "usado", "disponible"} en dólares, o {"error"}."""
    d = _get("/credits", llave)
    if "error" in d:
        return d
    cargado = float(d.get("total_credits") or 0)
    usado = float(d.get("total_usage") or 0)
    return {"cargado": cargado, "usado": usado,
            "disponible": max(0.0, cargado - usado)}


def comprobar_llave(llave: str) -> dict:
    """¿Sirve esta llave? {"ok", "etiqueta", "uso"} o {"error"}."""
    llave = (llave or "").strip()
    if not llave.startswith("sk-or-"):
        return {"error": "Una llave de OpenRouter empieza por «sk-or-»."}
    d = _get("/key", llave)
    if "error" in d:
        return d
    return {"ok": True, "etiqueta": d.get("label") or pista(llave),
            "uso": float(d.get("usage") or 0)}


def meses_empezados(desde: date, hasta: date) -> int:
    """Meses de suscripción que habrías pagado: cada mes empezado se cobra.

    Del 17/08 al 04/12 son 4: ago-sep, sep-oct, oct-nov y nov-dic.
    """
    if hasta < desde:
        return 0
    completos = (hasta.year - desde.year) * 12 + (hasta.month - desde.month)
    if hasta.day < desde.day:
        completos -= 1
    return completos + 1


def ahorro(gastado_usd: float, desde: date | None, hoy: date | None = None) -> dict:
    """Lo que habrías pagado con una suscripción frente a lo que costó Dilo."""
    if desde is None:
        return {"meses": 0, "suscripcion": 0.0, "dilo": gastado_usd, "ahorro": 0.0,
                "veces": 0}
    meses = meses_empezados(desde, hoy or date.today())
    sus = meses * SUSCRIPCION_USD_MES
    return {
        "meses": meses,
        "suscripcion": sus,
        "dilo": gastado_usd,
        "ahorro": max(0.0, sus - gastado_usd),
        # «24 veces menos»: redondeado hacia abajo, para no exagerar.
        "veces": math.floor(sus / gastado_usd) if gastado_usd > 0 else 0,
    }
