"""Diccionario personal y snippets.

El usuario los edita en un TOML de texto plano (`diccionario.toml` en la raíz).
Se eligió eso frente a una interfaz gráfica porque este proyecto se usa a base
de doble clic en archivos .bat: abrir el archivo en el Bloc de notas es más
rápido que cualquier ventana que se pudiera construir, y además permite
comentarios y copiar y pegar listas enteras.

El TOML es la fuente de verdad de lo que el usuario escribe a mano. SQLite
guarda los contadores de uso y lo que el sistema aprende solo. Al arrancar se
sincroniza el TOML hacia la base, conservando los contadores.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .. import log
from ..config import project_root
from ..format.literales import Abreviatura

PLANTILLA = '''\
# Diccionario personal de Dilo
#
# Edita este archivo y guarda. Dilo lo relee al arrancar.
#
# TÉRMINOS: palabras que el reconocedor escribe mal. Pon el término correcto
# y, opcionalmente, cómo suele oírse mal. Los alias ayudan mucho: son la pista
# de qué corregir.
#
#   [[termino]]
#   escribe = "Etxeberria"
#   suena   = ["echeberria", "echeverria", "ahumado"]
#
# `app` limita el término a una aplicación concreta (opcional):
#
# `nota` desambigua cuando la forma mal oida tambien es una palabra real:
#
#   [[termino]]
#   escribe = "bro"
#   suena   = ["Bruno", "Buro"]
#   nota    = "es una muletilla; si lleva articulo o apellido es un nombre real"
#
#   [[termino]]
#   escribe = "PostgreSQL"
#   suena   = ["postgres ese cu ele", "post gres"]
#   app     = "code.exe"

[[termino]]
escribe = "OpenRouter"
suena = ["open router", "openrauter"]

[[termino]]
escribe = "spanglish"
suena = ["espanglish"]


# SNIPPETS: atajos hablados que se expanden al escribir. Se resuelven en la
# etapa de pulido, así que funcionan aunque no los digas literalmente: decir
# "pon ahí mi correo" también dispara el snippet "mi correo".
#
#   [[snippet]]
#   digo     = "mi correo"
#   escribe  = "tu.correo@ejemplo.com"

[[snippet]]
digo = "mi correo"
escribe = "tu.correo@ejemplo.com"


# ABREVIATURAS: lo que dices entero y quieres escrito corto. Esto NO es el
# diccionario de arriba. Un término arregla lo que el reconocedor oyó MAL y
# hace falta criterio, así que cuesta una llamada de pulido (~600 ms). Una
# abreviatura es una sustitución literal: se aplica siempre, aquí mismo, en
# microsegundos y sin red.
#
#   [[abreviatura]]
#   digo    = "por ejemplo"
#   escribe = "p. ej."
#
# El punto final no se duplica ("etcétera." -> "etc."), la mayúscula se
# traslada ("Etcétera" -> "Etc.") y la tilde es opcional al dictar.
# `no_tras` desactiva la regla detrás de esas palabras: sirve para las que
# también son sustantivo ("y así un largo etcétera" no se abrevia nunca).
# Para apagar una regla de fábrica, decláralala con escribe = "".

[[abreviatura]]
digo    = "etcétera"
escribe = "etc."
'''


@dataclass
class Termino:
    escribe: str
    suena: list[str]
    app: str = ""
    # Aclaracion para desambiguar. Hace falta cuando la forma mal oida es
    # tambien una palabra legitima: "Bruno" es un nombre real, asi que sin una
    # nota el corrector o no arregla nunca "bro", o destroza a los Brunos.
    nota: str = ""


@dataclass
class Snippet:
    digo: str
    escribe: str


def ruta() -> Path:
    return project_root() / "diccionario.toml"


def crear_si_falta() -> Path:
    p = ruta()
    if not p.exists():
        p.write_text(PLANTILLA, encoding="utf-8")
        log.write(f"diccionario: creado {p.name} con la plantilla")
    return p


def cargar() -> tuple[list[Termino], list[Snippet], list[Abreviatura], str]:
    """Lee el TOML. Devuelve (términos, snippets, abreviaturas, error).

    Un TOML mal formado no puede tumbar el dictado: se registra el error y se
    sigue sin diccionario.
    """
    p = crear_si_falta()
    try:
        datos = tomllib.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:
        aviso = f"{type(exc).__name__}: {exc}"
        log.write(f"diccionario: {p.name} tiene un error — {aviso}")
        return [], [], [], aviso

    terminos = []
    for t in datos.get("termino", []):
        escribe = str(t.get("escribe", "")).strip()
        if not escribe:
            continue
        suena = [str(s).strip() for s in t.get("suena", []) if str(s).strip()]
        terminos.append(Termino(escribe, suena, str(t.get("app", "")).strip(),
                                str(t.get("nota", "")).strip()))

    snippets = []
    for s in datos.get("snippet", []):
        digo = str(s.get("digo", "")).strip()
        escribe = str(s.get("escribe", "")).strip()
        if digo and escribe:
            snippets.append(Snippet(digo, escribe))

    # Las abreviaturas NO pasan por SQLite ni por el prompt: son sustitución
    # literal local. Mantenerlas lejos de store.terminos() es lo que garantiza
    # que no acaben forzando una llamada de pulido por la puerta de atrás.
    abrevs = []
    for a in datos.get("abreviatura", []):
        digo = str(a.get("digo", "")).strip()
        if digo:
            abrevs.append(Abreviatura(
                digo, str(a.get("escribe", "")).strip(),
                tuple(str(p).strip() for p in a.get("no_tras", [])
                      if str(p).strip()),
            ))

    return terminos, snippets, abrevs, ""


def sincronizar(store, terminos: list[Termino], snippets: list[Snippet]) -> None:
    """Vuelca el TOML a SQLite conservando los contadores de uso.

    Los términos que el sistema aprendió solo (origen='aprendido') no se tocan:
    viven únicamente en la base.
    """
    if store is None or store.error:
        return
    conn = store._conn()
    ahora = datetime.now().isoformat(timespec="seconds")

    conn.execute("DELETE FROM terminos WHERE origen = 'manual'")
    conn.executemany(
        """INSERT INTO terminos (termino, alias, ambito, usos, activo, origen, creado)
           VALUES (?,?,?,0,1,'manual',?)
           ON CONFLICT(termino) DO UPDATE SET
             alias = excluded.alias, ambito = excluded.ambito, activo = 1""",
        # La nota viaja como una línea más de `alias`, con prefijo. Evita una
        # migración de esquema para un campo de texto opcional, y `para_prompt`
        # la separa al leer.
        [(t.escribe, "\n".join(t.suena + ([f"NOTA:{t.nota}"] if t.nota else [])),
          t.app, ahora) for t in terminos],
    )
    conn.execute("DELETE FROM snippets")
    conn.executemany(
        "INSERT INTO snippets (disparador, expansion, usos, creado) VALUES (?,?,0,?)",
        [(s.digo, s.escribe, ahora) for s in snippets],
    )
    conn.commit()
    log.write(f"diccionario: {len(terminos)} términos y {len(snippets)} snippets")


def para_prompt(store, app: str, transcript: str, maximo: int = 40) -> list[str]:
    """Selecciona los términos que vale la pena meter en el prompt.

    Meter cientos diluye el sesgo y cuesta tokens sin mejorar nada. Se priorizan
    los que parecen estar EN el transcript (por término o por alias), y se
    completa con los más usados históricamente.
    """
    if store is None:
        return []
    todos = store.terminos(app)
    if not todos:
        return []

    bajo = transcript.lower()
    relevantes: list[str] = []
    resto: list[str] = []
    for termino, alias in todos:
        notas = [a[5:] for a in alias if a.startswith("NOTA:")]
        formas = [a for a in alias if not a.startswith("NOTA:")]
        aparece = termino.lower() in bajo or any(a.lower() in bajo for a in formas)
        entrada = f"{termino} (se oye como: {', '.join(formas)})" if formas else termino
        if notas:
            entrada += f" — {notas[0]}"
        (relevantes if aparece else resto).append(entrada)

    return (relevantes + resto)[:maximo]


def snippets_para_prompt(store) -> list[str]:
    if store is None:
        return []
    return [f'"{d}" significa: {e}' for d, e in store.snippets()]
