"""El aprendizaje: minado de correcciones y promoción al diccionario.

Lo que de verdad hay que verificar no es que aprenda, sino que NO aprenda
basura: el pulido cambia decenas de cosas en cada dictado (puntuación,
muletillas, mayúsculas) y casi ninguna es una corrección de vocabulario.
Un diccionario envenenado sería peor que no tener diccionario.
"""

import sys
import tempfile
from pathlib import Path

from dilo.learn import corrections
from dilo.store.db import Store

failures = []


def check(label, cond, detail=""):
    print(f"  {'[ok]  ' if cond else '[FALLA]'} {label}{'  — ' + detail if detail else ''}")
    if not cond:
        failures.append(label)


CASOS = [
    {
        "nombre": "aprende un término mal oído",
        "crudo": "le mandé el request a open rauter y falló",
        "pulido": "Le mandé el request a OpenRouter y falló.",
        "espera": [("rauter", "OpenRouter")],
    },
    {
        "nombre": "aprende un apellido",
        "crudo": "hola soy samuel echeverria",
        "pulido": "Hola, soy Marta Etxeberria.",
        "espera": [("echeverria", "Etxeberria")],
    },
    {
        "nombre": "NO aprende del borrado de muletillas",
        "crudo": "eh bueno o sea el proyecto va bien",
        "pulido": "El proyecto va bien.",
        "espera": [],
    },
    {
        "nombre": "NO aprende de poner una tilde",
        "crudo": "el codigo esta roto y la conexion fallo",
        "pulido": "El código está roto y la conexión falló.",
        "espera": [],
    },
    {
        "nombre": "NO aprende de mayúsculas",
        "crudo": "hola juan como estas",
        "pulido": "Hola Juan, cómo estás.",
        "espera": [],
    },
    {
        "nombre": "NO aprende cuando el pulido reescribe la idea",
        "crudo": "quiero que hagamos esto de una manera bastante distinta a la anterior",
        "pulido": "Hagámoslo diferente.",
        "espera": [],
    },
    {
        "nombre": "NO aprende de palabras que no se parecen",
        "crudo": "vamos a revisar el martes",
        "pulido": "Vamos a revisar el presupuesto.",
        "espera": [],
    },
]


def main():
    print()
    for caso in CASOS:
        pares = corrections.extraer(caso["crudo"], caso["pulido"])
        esperado = [(o.lower(), c) for o, c in caso["espera"]]
        obtenido = [(o.lower(), c) for o, c in pares]
        ok = (obtenido == esperado if esperado
              else not obtenido)
        check(caso["nombre"], ok,
              f"sacó {obtenido}, esperaba {esperado or 'nada'}")

    # --- promoción al diccionario ---
    print()
    tmp = Path(tempfile.mkdtemp()) / "dilo.db"
    store = Store(ruta=tmp)
    store.start()

    for _ in range(2):
        store._anotar_correccion("rauter", "OpenRouter", "opera.exe")
    check("con 2 apariciones todavía no promueve",
          not store.correcciones_maduras(3), "hace falta ver el patrón repetido")

    store._anotar_correccion("rauter", "OpenRouter", "opera.exe")
    check("a la tercera ya está madura", len(store.correcciones_maduras(3)) == 1)

    promovidas = corrections.promover(store, minimo=3)
    check("se promueve al diccionario", promovidas == [("rauter", "OpenRouter")],
          str(promovidas))

    terminos = dict(store.terminos())
    check("el término queda con su alias",
          "OpenRouter" in terminos and "rauter" in terminos["OpenRouter"],
          str(terminos))

    check("no se promueve dos veces", corrections.promover(store, minimo=3) == [])

    # --- diff manual, con filtros relajados ---
    print()
    manual = corrections.diff_manual(
        "reunión con el equipo de infra el lunes",
        "reunión con el equipo de Infra el martes",
    )
    check("el diff manual capta lo que el automático descartaría",
          ("lunes", "martes") in manual, str(manual))

    store.stop()
    # --- gramatica que NO debe aprenderse ---
    # Los tres primeros salieron de la base real del usuario: el sistema los
    # estaba anotando, y a la tercera aparicion habrian entrado al diccionario.
    print()
    for oido, correcto in [("steps", "step"), ("form", "forms"),
                           ("revisa", "revises"), ("archivo", "archivos"),
                           ("deberia", "deberian")]:
        pares = corrections.extraer(f"tengo que ver el {oido} de la pagina",
                                    f"Tengo que ver el {correcto} de la pagina.")
        check(f"no aprende la flexion «{oido}» -> «{correcto}»",
              (oido, correcto) not in pares, str(pares))
    # Y que el filtro no se lleve por delante el vocabulario de verdad.
    from dilo.learn.corrections import _solo_flexion
    for oido, correcto in [("rauter", "OpenRouter"), ("Brow", "bro"),
                           ("sink", "zinc"), ("postgres", "PostgreSQL")]:
        check(f"sigue aprendiendo «{oido}» -> «{correcto}»",
              not _solo_flexion(oido, correcto))

    print()
    if failures:
        print(f"  {len(failures)} fallas: {failures}\n")
        return 1
    print("  Todo en orden.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
