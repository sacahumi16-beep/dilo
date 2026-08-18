"""Fechas dictadas en palabras -> cifras, en local y sin red.

El reconocedor escribe lo que oye: «dieciocho de agosto de dos mil veintiséis»,
o en inglés «Eighteen of August of two thousand twenty-six». Ninguna de las dos
es lo que nadie quiere ver en un documento.

Se intentó primero por el pulido, que es donde parecía que tocaba. No funciona:
probadas tres redacciones distintas de la regla —al final de las reglas, dentro
de la regla del idioma, y antes que ninguna otra— el modelo convierte el
español pero NUNCA el inglés. Salida real de las tres:

    La reunión es el cinco de septiembre…  -> La reunión es el 05/09/2025.
    Date: Eighteen of August of two thousand twenty-six.  -> sin tocar (3/3)

La regla 1 le prohíbe tocar el idioma del original y eso pesa más que cualquier
instrucción que se le añada. Como el caso que importa es justo el inglés, la
conversión baja aquí: una tabla de palabras y una forma fija, sin criterio que
delegar y sin llamada que pagar.

Solo se convierte cuando la forma es inequívocamente una fecha: un día, un mes
con nombre, y opcionalmente un año. Un número suelto, una hora o una cantidad
no se tocan nunca.
"""

from __future__ import annotations

import re
import unicodedata

# Formato de salida. Va aquí y no en el prompt porque es una preferencia de
# escritura, no algo que el modelo deba decidir cada vez.
DIA_MES_ANIO = "dd/mm/aaaa"
MES_DIA_ANIO = "mm/dd/aaaa"

_MESES = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6,
    "julio": 7, "agosto": 8, "septiembre": 9, "setiembre": 9, "octubre": 10,
    "noviembre": 11, "diciembre": 12,
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11,
    "december": 12,
    # Abreviaturas inglesas, que el reconocedor produce en texto tecnico.
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8,
    "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
}

# Dias 1..31 en palabra. Se incluyen los ordinales porque en ingles la fecha
# casi siempre se dice asi ("the third of March") y en espanol el dia 1 tambien
# ("primero de agosto").
_DIAS: dict[str, int] = {
    "primero": 1, "uno": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5,
    "seis": 6, "siete": 7, "ocho": 8, "nueve": 9, "diez": 10, "once": 11,
    "doce": 12, "trece": 13, "catorce": 14, "quince": 15, "dieciseis": 16,
    "diecisiete": 17, "dieciocho": 18, "diecinueve": 19, "veinte": 20,
    "veintiuno": 21, "veintiuna": 21, "veintidos": 22, "veintitres": 23,
    "veinticuatro": 24, "veinticinco": 25, "veintiseis": 26,
    "veintisiete": 27, "veintiocho": 28, "veintinueve": 29, "treinta": 30,
    "treinta y uno": 31,
    "first": 1, "one": 1, "second": 2, "two": 2, "third": 3, "three": 3,
    "fourth": 4, "four": 4, "fifth": 5, "five": 5, "sixth": 6, "six": 6,
    "seventh": 7, "seven": 7, "eighth": 8, "eight": 8, "ninth": 9, "nine": 9,
    "tenth": 10, "ten": 10, "eleventh": 11, "eleven": 11, "twelfth": 12,
    "twelve": 12, "thirteenth": 13, "thirteen": 13, "fourteenth": 14,
    "fourteen": 14, "fifteenth": 15, "fifteen": 15, "sixteenth": 16,
    "sixteen": 16, "seventeenth": 17, "seventeen": 17, "eighteenth": 18,
    "eighteen": 18, "nineteenth": 19, "nineteen": 19, "twentieth": 20,
    "twenty": 20, "twenty-first": 21, "twenty-one": 21, "twenty-second": 22,
    "twenty-two": 22, "twenty-third": 23, "twenty-three": 23,
    "twenty-fourth": 24, "twenty-four": 24, "twenty-fifth": 25,
    "twenty-five": 25, "twenty-sixth": 26, "twenty-six": 26,
    "twenty-seventh": 27, "twenty-seven": 27, "twenty-eighth": 28,
    "twenty-eight": 28, "twenty-ninth": 29, "twenty-nine": 29,
    "thirtieth": 30, "thirty": 30, "thirty-first": 31, "thirty-one": 31,
}

# Decenas para armar el año: "dos mil veinticinco", "two thousand twenty-five".
_MIL = ("mil", "thousand")


def _plano(s: str) -> str:
    """Minúsculas, sin tildes y con los guiones como espacios.

    El reconocedor alterna «twenty-six» y «twenty six» en la misma sesión, y
    «veintiseis» con y sin tilde. Normalizar aquí evita duplicar cada entrada
    de las tablas.
    """
    d = unicodedata.normalize("NFD", s.lower().replace("-", " "))
    return " ".join("".join(c for c in d if not unicodedata.combining(c)).split())


# Las tablas se consultan siempre en forma plana.
_DIAS_P = {_plano(k): v for k, v in _DIAS.items()}
_MESES_P = {_plano(k): v for k, v in _MESES.items()}

_NOMBRES_MES = "|".join(sorted(_MESES, key=len, reverse=True))

# Ni los días ni los años se enumeran dentro de la expresión regular. Meter las
# palabras ahí obliga a duplicar cada una con y sin tilde y con guion o espacio
# («veintiséis», «veintiseis», «twenty-six», «twenty six»), y el primer intento
# se rompió justo por eso: «two thousand twenty-six» salía como «2020-six».
#
# Aquí se captura genérico —hasta tres palabras— y quien decide es la tabla,
# que consulta en forma plana. Si no valida, la frase se devuelve intacta.
_PAL = r"[^\W\d_]+"
_HASTA_3 = rf"{_PAL}(?:[-\s]{_PAL}){{0,2}}"
_DIA = rf"(?:\d{{1,2}}|{_HASTA_3})"
_ANIO = rf"(?:\d{{4}}|(?:dos|two)\s+(?:mil|thousand)(?:\s+{_HASTA_3})?)"

# «18 de agosto de 2026» · «dieciocho de agosto» · «eighteen of August of 2026»
# El artículo NO se captura: comérselo dejaba «El primero de agosto» en
# «01/08», perdiendo la mayúscula que abría la frase.
_ES_EN = re.compile(
    rf"(?<!\w)(?P<dia>{_DIA})\s+(?:de|of)\s+(?P<mes>{_NOMBRES_MES})\b"
    rf"(?:\s*,?\s*(?:de|of)?\s*(?P<anio>{_ANIO})\b)?",
    re.IGNORECASE)

# «August eighteenth, two thousand twenty-six» · «August 18 2026»
_MES_PRIMERO = re.compile(
    rf"(?<!\w)(?P<mes>{_NOMBRES_MES})\s+(?P<dia>{_DIA})\b"
    rf"(?:\s*,?\s*(?P<anio>{_ANIO})\b)?",
    re.IGNORECASE)


def _anio_a_numero(txt: str | None) -> int | None:
    if not txt:
        return None
    t = _plano(txt)
    if t.isdigit() and len(t) == 4:
        return int(t)
    partes = t.split()
    if len(partes) < 2 or partes[0] not in ("dos", "two") or partes[1] not in _MIL:
        return None
    resto = " ".join(partes[2:]).strip()
    if not resto:
        return 2000
    # El resto del año usa las mismas palabras que los días (1..31 cubre de
    # 2001 a 2031, que es todo lo que alguien dicta en la práctica).
    n = _DIAS_P.get(resto)
    return 2000 + n if n is not None else None


def _dia_a_numero(txt: str) -> tuple[int, str] | None:
    """Devuelve (día, lo que sobraba por delante).

    La captura es de hasta tres palabras porque «treinta y uno» las necesita,
    pero en «La reunión es el cinco de septiembre» se lleva por delante «es el».
    En vez de complicar la expresión regular, aquí se van soltando palabras por
    la izquierda hasta que la tabla reconoce algo. Lo que sobra se vuelve a
    emitir tal cual, así que no se pierde ni un carácter.
    """
    palabras = txt.split()
    for i in range(len(palabras)):
        cola = " ".join(palabras[i:])
        t = _plano(cola)
        if t.isdigit():
            n = int(t)
            if 1 <= n <= 31:
                return n, " ".join(palabras[:i])
            return None
        if t in _DIAS_P:
            return _DIAS_P[t], " ".join(palabras[:i])
    return None


def _formatear(dia: int, mes: int, anio: int | None, orden: str) -> str:
    if anio is None:
        # Sin año no se inventa uno: se deja la fecha corta.
        return (f"{dia:02d}/{mes:02d}" if orden == DIA_MES_ANIO
                else f"{mes:02d}/{dia:02d}")
    return (f"{dia:02d}/{mes:02d}/{anio}" if orden == DIA_MES_ANIO
            else f"{mes:02d}/{dia:02d}/{anio}")


def aplicar(texto: str, orden: str = DIA_MES_ANIO) -> str:
    """Convierte las fechas dictadas en palabras. Una pasada, sin red."""
    if not texto:
        return texto

    def sustituir(m: re.Match) -> str:
        leido = _dia_a_numero(m.group("dia"))
        mes = _MESES_P.get(_plano(m.group("mes")))
        if leido is None or mes is None:
            return m.group(0)
        dia, sobra = leido
        anio_txt = m.groupdict().get("anio")
        anio = _anio_a_numero(anio_txt)
        # Si se dijo algo que parecía un año pero no se supo leer, se deja la
        # frase entera intacta: mejor una fecha en palabras que una mutilada.
        if anio_txt and anio is None:
            return m.group(0)
        fecha = _formatear(dia, mes, anio, orden)
        return f"{sobra} {fecha}" if sobra else fecha

    return _MES_PRIMERO.sub(sustituir, _ES_EN.sub(sustituir, texto))
