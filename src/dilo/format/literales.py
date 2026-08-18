"""Sustituciones literales locales, justo antes de inyectar.

Esto NO es el diccionario. El diccionario existe para arreglar lo que el
reconocedor oyó mal, y para eso hace falta criterio: hay que mirar el contexto
para saber si "Bruno" era "bro" o era una persona. Ese criterio lo pone el LLM,
y por eso los alias del diccionario fuerzan una llamada de pulido.

Aquí el caso es el contrario. El reconocedor oyó BIEN: la persona dijo
"etcétera" y eso es exactamente lo que se escribió. Lo que quiere es que se
escriba más corto, siempre, sin excepciones y sin que nadie lo piense. No hay
nada que decidir, así que no hay ninguna razón para pagar una llamada de red.

De ahí la regla que manda sobre este módulo: **coste de latencia cero**. Una
expresión regular ya compilada al arrancar, una pasada sobre el texto final.
Estas reglas no llegan nunca al filtro `necesita_pulido()` ni al prompt: si
llegaran, cada "etcétera" costaría ~600 ms, que es justo el problema que este
módulo viene a evitar.

Una sola pasada, de izquierda a derecha, sin releer lo que ya se escribió. Eso
hace la etapa idempotente por construcción: aplicarla dos veces da lo mismo que
aplicarla una, y una regla que se contenga a sí misma no puede entrar en bucle.

Aquí un falso positivo no cuesta milisegundos, cuesta texto corrompido en el
documento de alguien. Por eso, ante la duda, la etapa NO sustituye: se calla y
deja pasar el texto tal cual.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass

# Cada letra se empareja también con sus variantes acentuadas. El reconocedor
# unas veces pone la tilde y otras no, y el usuario que escriba la regla a mano
# tampoco tiene por qué acordarse.
_ACENTOS = {
    "a": "aáàâä", "e": "eéèêë", "i": "iíìîï",
    "o": "oóòôö", "u": "uúùûü", "y": "yý",
}

# La ñ y la ç NO son "la n con un adorno": son letras distintas. Por eso van
# aparte y en UNA SOLA DIRECCIÓN — una regla escrita con ñ acepta que el
# reconocedor haya puesto n, pero una regla escrita con n jamás toca una ñ.
# Sin esto, una regla sobre "anos" reescribiría "años", que es exactamente el
# tipo de corrupción silenciosa que este módulo no se puede permitir.
_DIRECCIONAL = {"ñ": "nñ", "ç": "cç"}

# Delante de un determinante o de un adjetivo, "etcétera" ya no es la coletilla
# que se abrevia: es un sustantivo ("y así un largo etcétera"). No hay forma de
# distinguirlo por la palabra en sí, pero sí por lo que la precede.
DETERMINANTES: tuple[str, ...] = (
    "un", "una", "el", "la", "los", "las",
    "ese", "este", "aquel", "largo", "mismo", "otro", "gran",
)

# Se admiten comillas entre la palabra y el punto final: 'Dijo "etcétera".' no
# debe acabar en 'Dijo "etc.".'. Los paréntesis y corchetes quedan FUERA a
# propósito: ahí el punto es el de la frase de fuera y "(etc.)." es correcto.
_CIERRES = "\"'»”’"


@dataclass(frozen=True)
class Abreviatura:
    """`digo` se dice hablando; `escribe` es lo que aparece en pantalla.

    `no_tras` son palabras que, si aparecen justo delante, desactivan la regla
    en esa aparición concreta.
    """

    digo: str
    escribe: str
    no_tras: tuple[str, ...] = ()


# Se entrega una regla de fábrica, la que pidió el usuario. Va aquí y no solo en
# la plantilla del TOML porque quien ya tiene un diccionario.toml creado nunca
# vería la plantilla nueva. Para desactivarla basta con declararla vacía:
#
#   [[abreviatura]]
#   digo = "etcétera"
#   escribe = ""
POR_DEFECTO: tuple[Abreviatura, ...] = (
    Abreviatura("etcétera", "etc.", DETERMINANTES),
)

# Una regla de un solo carácter casaría en media frase. Se descarta con aviso.
_MINIMO = 2


def _sin_tildes(s: str) -> str:
    d = unicodedata.normalize("NFD", s)
    return "".join(c for c in d if unicodedata.category(c) != "Mn")


def _clase(ch: str) -> str:
    """Un carácter del patrón, abierto a sus variantes acentuadas."""
    directa = _DIRECCIONAL.get(ch.lower())
    if directa:
        return f"[{directa}]"
    base = _sin_tildes(ch).lower()
    variantes = _ACENTOS.get(base)
    return f"[{variantes}]" if variantes else re.escape(ch)


def _patron_de(digo: str) -> str:
    """Patrón de una regla: tolerante a tildes y a espacios de más.

    Los espacios se vuelven `\\s+` para que "por  ejemplo" siga casando; el
    pulido a veces reparte los espacios distinto. Que `\\s+` se trague también
    un salto de línea es un efecto colateral, y `_sustituir` lo desactiva.
    """
    partes: list[str] = []
    for trozo in re.split(r"(\s+)", digo.strip()):
        if not trozo:
            continue
        partes.append(r"\s+" if trozo.isspace() else "".join(_clase(c) for c in trozo))
    return "".join(partes)


def _bloqueo_de(no_tras: tuple[str, ...]) -> re.Pattern | None:
    """Regex que mira lo que hay ANTES de la coincidencia."""
    palabras = [p.strip() for p in no_tras if p.strip()]
    if not palabras:
        return None
    alternancia = "|".join(_patron_de(p) for p in palabras)
    return re.compile(rf"(?<!\w)(?:{alternancia})\s+$", re.IGNORECASE)


def _con_caja(origen: str, escribe: str) -> str:
    """Traslada la caja de lo que se dijo a lo que se escribe.

    Si `escribe` ya trae mayúsculas puestas por el autor de la regla ("EE. UU.",
    "WhatsApp"), se respeta tal cual: ahí la caja es parte de la respuesta, no
    algo que herede de la frase.
    """
    if any(c.isupper() for c in escribe):
        return escribe
    letras = [c for c in origen if c.isalpha()]
    if len(letras) > 1 and all(c.isupper() for c in letras):
        return escribe.upper()                      # ETCÉTERA -> ETC.
    if origen[:1].isupper():
        return escribe[:1].upper() + escribe[1:]    # Etcétera -> Etc.
    return escribe


class Reglas:
    """Las abreviaturas ya compiladas. Se construye una vez, al arrancar."""

    __slots__ = ("reglas", "rx", "_bloqueos", "_de_una_linea")

    def __init__(self, reglas: list[Abreviatura]) -> None:
        if not reglas:
            # Sin esto la alternancia saldría vacía y el patrón casaría en
            # TODAS partes, reescribiendo el texto entero. Que falle al
            # construirse y no en silencio sobre el documento de alguien.
            raise ValueError("Reglas necesita al menos una abreviatura")
        # Las más largas primero: si alguien declara "por ejemplo" y también
        # "por", la alternancia tiene que probar la larga antes. A igual
        # longitud, orden alfabético: hace la compilación reproducible y, de
        # paso, deja "ano" delante de "año" (el patrón estricto antes que el
        # tolerante).
        self.reglas = sorted(reglas, key=lambda r: (-len(r.digo), r.digo))
        self._bloqueos = [_bloqueo_de(r.no_tras) for r in self.reglas]
        self._de_una_linea = [not re.search(r"[\r\n]", r.digo) for r in self.reglas]
        alternancia = "|".join(
            f"(?P<a{i}>{_patron_de(r.digo)})" for i, r in enumerate(self.reglas)
        )
        # `(?<!\w)`/`(?!\w)` en vez de `\b`: valen igual dentro de una palabra
        # y además funcionan cuando la regla empieza o acaba en un signo.
        # `cola` se traga la puntuación final para poder fundirla con el punto
        # de la abreviatura; sin eso "etcétera." acabaría en "etc..".
        self.rx = re.compile(
            rf"(?<!\w)(?:{alternancia})(?!\w)"
            rf"(?P<cierre>[{re.escape(_CIERRES)}]*)(?P<cola>\.+|…)?",
            re.IGNORECASE,
        )

    def _sustituir(self, m: re.Match) -> str:
        for i, regla in enumerate(self.reglas):
            origen = m.group(f"a{i}")
            if origen is not None:
                break
        else:                                   # pragma: no cover - imposible
            return m.group(0)

        # Un salto de línea en medio de una regla de varias palabras no es "un
        # espacio raro": son dos renglones distintos, casi siempre dos entradas
        # de una lista. Ni se juntan ni se pierde el salto — no se toca nada.
        if self._de_una_linea[i] and ("\n" in origen or "\r" in origen):
            return m.group(0)

        # Lo que va delante puede desactivar la regla ("un largo etcétera").
        bloqueo = self._bloqueos[i]
        if bloqueo is not None and bloqueo.search(m.string[:m.start()]):
            return m.group(0)

        salida = _con_caja(origen, regla.escribe)
        cierre = m.group("cierre") or ""
        cola = m.group("cola")
        if not cola:
            return salida + cierre
        if not salida.endswith("."):
            return salida + cierre + cola       # "km" + "." -> "km."
        if cola == "…":
            return salida[:-1] + cierre + cola  # "etc." + "…" -> "etc…"
        # El punto de la abreviatura ES el punto de la frase. De tres puntos
        # suspensivos se absorbe uno y quedan tres: "etcétera..." -> "etc...".
        return salida + cierre + cola[1:]


def compilar(
    reglas: list[Abreviatura] | None = None,
    aviso: Callable[[str], None] | None = None,
) -> Reglas | None:
    """Mezcla las reglas de fábrica con las del usuario y compila.

    Una regla del usuario con el mismo `digo` pisa a la de fábrica (y hereda su
    `no_tras` si no declara uno propio); si su `escribe` está vacío, la borra.
    Devuelve None si no queda ninguna, que es la señal para que `aplicar` no
    haga absolutamente nada.

    La clave de deduplicación es el texto tal cual, plegado por caja y nada
    más. Plegar también las tildes juntaría "año" y "ano", que son reglas
    distintas, y una de las dos desaparecería sin que nadie se enterase.

    `aviso` recibe las reglas descartadas. Se descartan en silencio no, a
    gritos: una regla que el usuario escribió y que no va a aplicarse nunca es
    justo el tipo de cosa que se pasa media tarde buscando.
    """
    por_clave: dict[str, Abreviatura] = {}
    for r in list(POR_DEFECTO) + list(reglas or []):
        digo = r.digo.strip()
        if not digo:
            continue
        clave = digo.casefold()
        previa = por_clave.get(clave)
        no_tras = tuple(r.no_tras) or (previa.no_tras if previa else ())
        por_clave[clave] = Abreviatura(digo, r.escribe.strip(), no_tras)

    vivas: list[Abreviatura] = []
    for r in por_clave.values():
        if not r.escribe:
            continue                            # desactivada a propósito
        if len(r.digo) < _MINIMO:
            if aviso is not None:
                aviso(f"abreviatura ignorada: «{r.digo}» es de un solo "
                      f"carácter y casaría en media frase")
            continue
        vivas.append(r)

    return Reglas(vivas) if vivas else None


def aplicar(texto: str, reglas: Reglas | None) -> str:
    """Una pasada. Es lo último que le pasa al texto antes de inyectarlo."""
    if not texto or reglas is None:
        return texto
    return reglas.rx.sub(reglas._sustituir, texto)


def mayuscula_inicial(texto: str, terminos: list[str]) -> str:
    """Repara la minúscula que arrastra un término del diccionario.

    El diccionario declara la forma canónica del término («bro», en
    minúscula porque es como se escribe en mitad de una frase), y el modelo
    la copia tal cual, también cuando abre el dictado: «bro, te paso esto».
    Medido, salía mal 2 de cada 6 veces, y ninguna redacción de la nota lo
    arregló del todo — es copia literal, no una decisión de estilo.

    Se toca ÚNICAMENTE cuando la primera palabra es uno de esos términos. No
    es un «capitaliza siempre»: eso destrozaría un `npm install` dictado a
    una terminal o un identificador de código.
    """
    if not texto or not terminos:
        return texto
    i = 0
    while i < len(texto) and not texto[i].isalpha():
        i += 1                      # saltar comillas o signos de apertura
    if i >= len(texto) or not texto[i].islower():
        return texto
    fin = i
    while fin < len(texto) and texto[fin].isalpha():
        fin += 1
    primera = texto[i:fin].lower()
    if any(primera == t.strip().lower() for t in terminos if t.islower()):
        return texto[:i] + texto[i].upper() + texto[i + 1:]
    return texto
