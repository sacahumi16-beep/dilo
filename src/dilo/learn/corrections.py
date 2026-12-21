"""Correcciones que el sistema aprende solo.

Cada dictado ya produce dos textos: el transcript crudo del ASR y la salida de
la etapa de pulido. La diferencia entre ambos es señal gratis. Cuando el pulido
arregla el mismo término una y otra vez, ese arreglo se promueve a regla dura
del diccionario, y a partir de ahí va en el prompt: el modelo deja de tener que
adivinarlo cada vez.

Lo delicado es separar la señal del ruido. El pulido cambia MUCHAS cosas en
cada dictado —puntuación, mayúsculas, muletillas, concordancia— y casi ninguna
es una corrección de vocabulario. Los filtros de abajo existen para quedarse
solo con lo que de verdad parece un término mal oído.
"""

from __future__ import annotations

import difflib
import re
import threading
import unicodedata

# Muletillas: el pulido las borra siempre, y eso no es una corrección de
# vocabulario que valga la pena aprender.
_RELLENO = {
    "eh", "em", "este", "esto", "pues", "o", "sea", "osea", "digamos", "como",
    "que", "bueno", "entonces", "um", "uh", "like", "you", "know", "so",
    "actually", "basically", "right", "okay", "ok", "mmm", "ajá", "aja",
}

_PALABRA = re.compile(r"[0-9A-Za-zÁÉÍÓÚÜÑáéíóúüñ][0-9A-Za-zÁÉÍÓÚÜÑáéíóúüñ'’-]*")


def palabras(texto: str) -> list[str]:
    return _PALABRA.findall(texto)


def _plano(palabra: str) -> str:
    """Minúsculas y sin tildes, para comparar."""
    sin = unicodedata.normalize("NFD", palabra.lower())
    return "".join(c for c in sin if unicodedata.category(c) != "Mn")


def _solo_acentos_o_mayusculas(a: str, b: str) -> bool:
    return _plano(a) == _plano(b)


# Terminaciones de flexion: plural, conjugacion, genero. Si las dos palabras se
# separan SOLO por una de estas, no es un termino mal oido — es el pulido
# arreglando la gramatica, que es su trabajo.
_INFLEXIONES = frozenset((
    "", "s", "es", "n", "an", "en", "a", "o", "e", "as", "os", "ar", "er",
    "ir", "ado", "ida", "ido", "aba", "ia", "eis", "ing", "ed", "est", "er",
))


def _solo_flexion(a: str, b: str) -> bool:
    """¿Son la misma palabra con distinta terminacion?

    Salio de mirar lo que el sistema estaba anotando de verdad en la base del
    usuario: «steps» -> «step», «form» -> «forms», «revisa» -> «revises». Las
    tres son gramatica, no vocabulario, y a la tercera aparicion se habrian
    promovido a termino del diccionario. Un termino ademas FUERZA la llamada de
    pulido, asi que el ruido no solo ensucia: cuesta latencia.

    Se exige raiz comun larga y que las DOS colas sean terminaciones de
    flexion. Pedir solo una dejaria fuera «postgres» -> «PostgreSQL», que si es
    un termino de verdad (cola «ql», que no es una flexion).
    """
    pa, pb = _plano(a), _plano(b)
    corto = min(len(pa), len(pb))
    comun = 0
    while comun < corto and pa[comun] == pb[comun]:
        comun += 1
    if comun < max(4, int(corto * 0.7)):
        return False
    cola_a, cola_b = pa[comun:], pb[comun:]
    return (len(cola_a) <= 3 and len(cola_b) <= 3
            and cola_a in _INFLEXIONES and cola_b in _INFLEXIONES)


def _parecidas(a: str, b: str, minimo: float = 0.55) -> bool:
    """¿Suenan lo bastante parecido como para ser la misma palabra mal oída?

    Sin este filtro entrarían sustituciones donde el pulido reescribió una idea,
    que no son correcciones de vocabulario y envenenarían el diccionario.
    """
    return difflib.SequenceMatcher(None, _plano(a), _plano(b)).ratio() >= minimo


def extraer(crudo: str, pulido: str, max_pares: int = 6) -> list[tuple[str, str]]:
    """Pares (lo que se oyó, lo que era) sacados del diff palabra a palabra.

    Solo se quedan las sustituciones que parecen un término mal reconocido:
    misma longitud de bloque, sin muletillas, con parecido fonético, y
    descartando lo que solo cambió de tilde o de mayúscula.
    """
    a, b = palabras(crudo), palabras(pulido)
    if not a or not b:
        return []

    pares: list[tuple[str, str]] = []
    matcher = difflib.SequenceMatcher(None, [_plano(x) for x in a],
                                      [_plano(x) for x in b])
    for etiqueta, i1, i2, j1, j2 in matcher.get_opcodes():
        if etiqueta != "replace":
            continue

        # Caso "varias palabras a una": es EL error típico con nombres propios
        # y de producto («open rauter» → «OpenRouter», «post gres» →
        # «PostgreSQL»). El ASR separa lo que va junto. Se compara la forma
        # unida, y se exige más parecido que en el caso normal porque aquí sí
        # se están fusionando cosas.
        if (j2 - j1) == 1 and 2 <= (i2 - i1) <= 3:
            unido = "".join(a[i1:i2])
            correcto = b[j1]
            if (_plano(correcto) not in _RELLENO and len(correcto) >= 4
                    and not _solo_acentos_o_mayusculas(unido, correcto)
                    and _parecidas(unido, correcto, minimo=0.7)):
                # Se guarda la última palabra oída, no la unión: es la que el
                # reconocedor escribe mal de verdad, y la que sirve de alias.
                pares.append((a[i2 - 1], correcto))
            continue

        # Bloques de distinto tamaño casi siempre son reescritura de una idea,
        # no una palabra mal oída. Un caso legítimo se pierde; muchos falsos
        # positivos se evitan.
        if (i2 - i1) != (j2 - j1):
            continue
        for oido, correcto in zip(a[i1:i2], b[j1:j2]):
            if _plano(oido) in _RELLENO or _plano(correcto) in _RELLENO:
                continue
            if _solo_acentos_o_mayusculas(oido, correcto):
                continue      # el pulido solo puso la tilde; no hay nada que aprender
            if _solo_flexion(oido, correcto):
                continue      # plural o conjugacion: gramatica, no vocabulario
            if len(correcto) < 3 or len(oido) < 3:
                continue
            if not _parecidas(oido, correcto):
                continue
            pares.append((oido, correcto))

    # Un dictado que produce veinte pares es reescritura, no corrección.
    return pares[:max_pares] if len(pares) <= max_pares else []


def diff_manual(antes: str, despues: str, max_pares: int = 20) -> list[tuple[str, str]]:
    """Pares de una corrección hecha a mano por el usuario.

    Aquí los filtros se relajan: si alguien se tomó la molestia de editar el
    texto, sus cambios son intencionales y valen más que cualquier heurística.
    """
    a, b = palabras(antes), palabras(despues)
    pares: list[tuple[str, str]] = []
    matcher = difflib.SequenceMatcher(None, [_plano(x) for x in a],
                                      [_plano(x) for x in b])
    for etiqueta, i1, i2, j1, j2 in matcher.get_opcodes():
        if etiqueta == "replace" and (i2 - i1) == (j2 - j1):
            for oido, correcto in zip(a[i1:i2], b[j1:j2]):
                if _plano(oido) != _plano(correcto) and len(correcto) >= 2:
                    pares.append((oido, correcto))
    return pares[:max_pares]


# Las correcciones hechas a mano maduran antes (ver learn/ediciones.py).
MINIMO_MANUAL = 2

# Promueven dos hilos: el del pulido y el vigilante de ediciones. Sin esto los
# dos podían ver el mismo par maduro e insertar dos veces el mismo término.
_PROMOVIENDO = threading.Lock()


def promover(store, minimo: int = 3) -> list[tuple[str, str]]:
    """Convierte en términos del diccionario las correcciones ya maduras.

    A partir de aquí el término viaja en el prompt del pulido, con la forma mal
    oída como alias: el modelo deja de tener que deducirlo cada vez.
    """
    if store is None or store.error:
        return []
    with _PROMOVIENDO:
        conn = store._conn()
        try:
            return _promover(store, conn, minimo)
        except Exception:
            conn.rollback()
            raise


def _promover(store, conn, minimo: int) -> list[tuple[str, str]]:
    maduras = store.correcciones_maduras(minimo, MINIMO_MANUAL)
    if not maduras:
        return []

    promovidas: list[tuple[str, str]] = []
    for fila in maduras:
        oido, correcto = fila["oido"], fila["correcto"]
        existente = conn.execute(
            "SELECT alias FROM terminos WHERE termino = ?", (correcto,)
        ).fetchone()
        if existente is None:
            conn.execute(
                """INSERT INTO terminos
                   (termino, alias, ambito, usos, activo, origen, creado)
                   VALUES (?,?,'',0,1,'aprendido',datetime('now'))""",
                (correcto, oido),
            )
        else:
            alias = [a for a in existente["alias"].split("\n") if a]
            if oido not in alias:
                alias.append(oido)
                conn.execute("UPDATE terminos SET alias = ? WHERE termino = ?",
                             ("\n".join(alias), correcto))
        conn.execute(
            "UPDATE correcciones SET promovida = 1 WHERE oido = ? AND correcto = ?",
            (oido, correcto),
        )
        promovidas.append((oido, correcto))
    conn.commit()
    return promovidas
