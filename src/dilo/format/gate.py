"""¿Hace falta pulir este transcript, o ya está limpio?

Medido sobre dictados reales: en el 60 % de los casos la etapa de pulido
devolvió exactamente el mismo texto que entró. Son ~860 ms y una llamada de red
gastados en no cambiar nada.

La regla de oro es la asimetría: saltarse un pulido que hacía falta deja texto
sucio en el documento; pulir de más solo cuesta tiempo. Por eso el filtro es
deliberadamente cobarde — ante cualquier señal, pule.
"""

from __future__ import annotations

import re

# Muletillas y arranques que el pulido siempre limpia. Si aparece una, hay
# trabajo que hacer.
_MULETILLAS = re.compile(
    # "ya sabes" y "y nada" son el "you know" espanol y salian sin tocar en
    # dictados reales del usuario. Anadirlas costo cero llamadas de mas: los
    # dictados que las llevan ya se pulian por otro motivo.
    r"(?:^|\s)(?:eh+|em+|este|o\s+sea|osea|pues|digamos|como\s+que|"
    r"bueno,?\s|um+|uh+|mmm+|aj[aá]|ya\s+sabes|y\s+nada|like|you\s+know|"
    r"i\s+mean)\b",
    re.IGNORECASE,
)

# Repetición inmediata de palabra: "quiero quiero", "el el".
_REPETIDA = re.compile(r"\b(\w+)\s+\1\b", re.IGNORECASE)

# Marcas de autocorrección hablada.
_CORRECCION = re.compile(
    r"\b(?:no,?\s+perd[oó]n|perd[oó]n,?\s+no|mejor\s+dicho|"
    r"quiero\s+decir|es\s+decir|o\s+mejor|digo|m[aá]s\s+bien)\b", re.IGNORECASE)

# Dictado de signos: "punto", "coma", "nueva línea" como instrucción.
_SIGNOS = re.compile(r"\b(?:punto\s+y\s+aparte|nueva\s+l[ií]nea|"
                     r"signo\s+de\s+interrogaci[oó]n|abre\s+comillas)\b",
                     re.IGNORECASE)

_FIN = ".!?…\"'»)"

# El reconocedor es un modelo chino y, en audio largo, cuela de vez en cuando
# una muletilla en su idioma: «嗯。» en mitad de una frase en inglés. Salido de
# un dictado real de 119 s. El texto por lo demás parecía perfecto —mayúscula
# al principio, punto al final— así que el filtro lo dejaba pasar sin pulir y
# el carácter llegaba al documento.
#
# Se marca cualquier cosa fuera del latino extendido y sus signos. No se borra
# aquí: se manda a pulir, y el pulido lo quita como la muletilla que es.
# Rangos permitidos: latino basico y extendido, sus signos y los simbolos
# de moneda. Se escriben con ord() y no con escapes de regex a proposito:
# un \x00 mal escapado mete un byte nulo en el archivo y deja de importar.
_PERMITIDO = (
    (0x20, 0x7E),      # ASCII imprimible
    (0xA0, 0x24F),     # latino-1 y latino extendido A y B
    (0x2000, 0x206F),  # comillas, rayas, puntos suspensivos
    (0x20A0, 0x20BF),  # euro y demas monedas
)


def _caracter_extrano(t: str) -> str:
    for ch in t:
        c = ord(ch)
        if c in (9, 10, 13):
            continue
        if not any(a <= c <= z for a, z in _PERMITIDO):
            return ch
    return ""


def necesita_pulido(texto: str, alias: list[str] | None = None,
                    max_palabras_limpias: int = 40) -> tuple[bool, str]:
    """Devuelve (hace_falta, motivo).

    `alias` son las formas mal oídas del diccionario del usuario: si aparece
    alguna, hay que pulir sí o sí, porque corregirlas es justo el trabajo que
    el diccionario existe para hacer.
    """
    t = texto.strip()
    if not t:
        return False, "vacío"

    if _MULETILLAS.search(t):
        return True, "tiene muletillas"
    if _REPETIDA.search(t):
        return True, "repite una palabra"
    if _CORRECCION.search(t):
        return True, "parece una autocorrección hablada"
    if _SIGNOS.search(t):
        return True, "dicta signos de puntuación"
    raro = _caracter_extrano(t)
    if raro:
        return True, f"tiene un carácter de otro alfabeto («{raro}»)"

    # El reconocedor casi nunca pone la apertura de interrogacion o
    # exclamacion, que en espanol es obligatoria. Es el arreglo mas frecuente
    # que hace el pulido en frases que por lo demas ya estan limpias.
    if ("?" in t and "¿" not in t) or ("!" in t and "¡" not in t):
        return True, "le falta la apertura de ¿ o ¡"

    # Por palabra completa, no por subcadena: "Buro" casaba dentro de
    # "burocracia" y "Brow" dentro de "brown", y cada falso positivo de estos
    # es una llamada de red de ~600 ms en un dictado que ya estaba limpio.
    for a in (alias or []):
        if a and re.search(rf"(?<!\w){re.escape(a)}(?!\w)", t, re.IGNORECASE):
            return True, f"contiene «{a}», que el diccionario corrige"

    palabras = t.split()
    # Los dictados largos casi siempre necesitan párrafos o algún arreglo, y
    # ahí el pulido se paga solo.
    if len(palabras) > max_palabras_limpias:
        return True, "es largo"
    # Sin mayúscula inicial o sin cierre, hay puntuación que poner.
    if not t[0].isupper():
        return True, "no empieza en mayúscula"
    if t[-1] not in _FIN:
        return True, "no termina en signo de cierre"

    return False, "ya viene limpio"
