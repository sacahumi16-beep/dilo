"""Command Mode: reescribir lo último dictado en vez de transcribir.

Si dices «hazlo más corto» justo después de dictar algo, no se escribe esa
frase: se reescribe el bloque anterior y se sustituye.

**El orden importa y no es el obvio.** Lo natural sería borrar el bloque viejo
y luego pegar el nuevo. Eso puede destruir texto: si la reescritura se rechaza
o el pegado falla, el bloque ya no está en ninguna parte y la persona lo
perdió. Aquí se pide la reescritura PRIMERO y solo se borra cuando hay un
reemplazo válido en la mano.

Sobre los falsos positivos: dictar «hazlo más corto» como texto literal tiene
que seguir siendo posible. Por eso se exige que (a) la frase empiece por un
imperativo de una lista cerrada, (b) sea corta, y (c) exista un bloque anterior
reciente. Las tres a la vez.
"""

from __future__ import annotations

import re
import time

# Imperativos de edición. Lista cerrada y corta a propósito: cada entrada nueva
# es una frase más que deja de poder dictarse literalmente.
_VERBOS = (
    r"h[aá]z(?:me)?lo", r"hazla", r"p[oó]n(?:lo|la|selo)?", r"c[aá]mbi[ae]lo",
    r"reesc[rí]?[ií]belo", r"reescr[ií]belo", r"acorta(?:lo)?", r"ac[oó]rtalo",
    r"al[aá]rgalo", r"res[uú]melo", r"tradu[czs][ce]?lo", r"tradúcelo",
    r"corr[ií]gelo", r"arr[eé]glalo", r"m[eé]jor[ae]lo", r"borra\s+eso",
    r"quita(?:le)?", r"convi[eé]rtelo", r"formatea(?:lo)?",
    r"make\s+it", r"rewrite\s+(?:it|that)", r"shorten\s+(?:it|that)",
    r"translate\s+(?:it|that)", r"summari[sz]e\s+(?:it|that)",
)
_PATRON = re.compile(r"^\s*(?:" + "|".join(_VERBOS) + r")\b", re.IGNORECASE)

MAX_PALABRAS = 14          # una orden es corta; un dictado normal no lo es
VENTANA_S = 180.0          # tras 3 minutos, «hazlo más corto» ya no es una orden

SYSTEM = """\
Reescribes un texto siguiendo una instrucción. Devuelves ÚNICAMENTE el texto
reescrito: sin comillas, sin preámbulo, sin explicar lo que cambiaste.

Reglas:
- Conserva el idioma del original. Nunca traduzcas salvo que la instrucción lo
  pida explícitamente.
- Conserva el sentido y los datos concretos (nombres, cifras, fechas).
- Aplica la instrucción y nada más. No añadas ideas nuevas.
- Si la instrucción no se puede aplicar, devuelve el texto original sin tocar.\
"""


class Ultimo:
    """El último bloque inyectado, para poder reescribirlo."""

    def __init__(self) -> None:
        self.texto = ""
        self.momento = 0.0
        self.app = ""

    def guardar(self, texto: str, app: str) -> None:
        self.texto = texto
        self.momento = time.perf_counter()
        self.app = app

    def limpiar(self) -> None:
        self.texto = ""

    def vigente(self, app: str) -> bool:
        return (
            bool(self.texto)
            and self.app == app          # no reescribir algo pegado en otra app
            and (time.perf_counter() - self.momento) < VENTANA_S
        )


def es_orden(transcript: str, ultimo: Ultimo, app: str) -> bool:
    if not ultimo.vigente(app):
        return False
    if len(transcript.split()) > MAX_PALABRAS:
        return False
    return bool(_PATRON.match(transcript))


def reescribir(formatter, texto: str, instruccion: str) -> str:
    """Devuelve el texto reescrito, o "" si no se pudo.

    Devolver "" y no el original es deliberado: quien llama debe distinguir
    «hay reemplazo» de «no lo hay», porque de eso depende que borre o no.
    """
    try:
        resp = formatter._client.post("/chat/completions", json={
            "model": formatter.model,
            "messages": [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content":
                    f"<instruccion>\n{instruccion}\n</instruccion>\n\n"
                    f"<texto>\n{texto}\n</texto>\n\n"
                    "Devuelve solo el contenido de <texto> reescrito."},
            ],
            "temperature": 0.2,
            "max_tokens": formatter.max_tokens,
        })
        resp.raise_for_status()
        salida = (resp.json()["choices"][0]["message"]["content"] or "").strip()
    except Exception:
        return ""

    salida = formatter._tidy(salida)
    if not salida:
        return ""
    # Una reescritura desbocada es peor que no reescribir: se reemplazaría un
    # bloque bueno por un ensayo del modelo.
    if len(salida) > max(200, len(texto) * 3):
        return ""
    return salida
