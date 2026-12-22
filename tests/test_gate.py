"""El filtro que decide si hace falta pulir.

La asimetria manda: saltarse un pulido necesario deja texto sucio en el
documento de alguien; pulir de mas solo cuesta tiempo. Por eso lo que de
verdad se prueba aqui es que NO se salte nada que hiciera falta.
"""

import sys

from dilo.format.gate import necesita_pulido

failures = []


def check(label, cond, detail=""):
    print(f"  {'[ok]  ' if cond else '[FALLA]'} {label}{'  — ' + detail if detail else ''}")
    if not cond:
        failures.append(label)


# (texto, debe_pulirse)
CASOS = [
    # Ya limpios: se pueden saltar
    ("Hola, esto es una prueba. Vamos a ver si funciona.", False),
    ("Listo, bro, perfecto. Eso me gustó.", False),
    ("I deployed the endpoint, and the build failed.", False),
    ("Mira, eso fue lo último que le dije.", False),
    # Muletillas
    ("eh bueno el proyecto va bien", True),
    ("o sea, siento que ahora es más lento", True),
    ("so um i think we should ship this", True),
    # Repeticion
    ("quiero quiero decir que el proyecto va bien.", True),
    # Autocorreccion hablada
    ("mándalo el martes, no perdón, el miércoles.", True),
    ("que el sistema no configure, digo, no confunda.", True),
    ("saber sobre cómo, o más bien sobre qué se va a construir.", True),
    # Puntuacion espanola
    ("Hola, cómo estás?", True),
    ("Qué barbaridad!", True),
    # Sin mayuscula o sin cierre
    ("si ustedes buscan no", True),
    ("esto no termina en punto", True),
    # Largo
    (("Palabra " * 45).strip() + ".", True),
    # Vacio
    ("", False),
]


def main():
    print()
    for texto, debe in CASOS:
        hace, motivo = necesita_pulido(texto)
        etiqueta = ("pule" if debe else "salta") + f": {texto[:44]!r}"
        check(etiqueta, hace == debe, "" if hace == debe else f"dijo {motivo!r}")

    print()
    # El diccionario manda: si aparece una forma mal oida, hay que pulir
    hace, motivo = necesita_pulido("Listo Bruno, eso ya quedó.", ["Bruno", "Buro"])
    check("pule si aparece un alias del diccionario", hace, motivo)
    hace, _ = necesita_pulido("Listo Bruno, eso ya quedó.", [])
    check("sin diccionario, ese mismo texto se saltaria", not hace,
          "por eso el diccionario tiene que llegar hasta el filtro")

    # Los alias se comparaban como subcadena: "Buro" casaba dentro de
    # "burocracia" y cada falso positivo cuesta una llamada de red.
    hace, _ = necesita_pulido("Hay mucha burocracia en ese trámite.", ["Buro"])
    check("un alias dentro de otra palabra NO dispara", not hace)
    hace, motivo = necesita_pulido("Buro, mira esto.", ["Buro"])
    check("pero como palabra suelta sí", hace, motivo)

    # Muletillas españolas que faltaban en la lista.
    for t in ["Ya sabes todas las instrucciones.", "Y nada, eso es todo."]:
        hace, motivo = necesita_pulido(t)
        check(f"pule: {t!r}", hace, motivo)


    # El reconocedor es un modelo chino y cuela su propia muletilla en audio
    # largo. Salido de un dictado real de 119 s en ingles.
    hace, motivo = necesita_pulido(
        "She was using the granular zinc. 嗯。 The objective is to measure it.")
    check("pule si aparece un caracter de otro alfabeto", hace, motivo)
    # Pero el latino extendido, los signos y las monedas son normales aqui.
    for t in ["The naïve approach costs $5.", "Necesito 20 € para el café.",
              "Está muy bien, ¿no crees?", "Se llama «Dilo» — con raya."]:
        hace, motivo = necesita_pulido(t)
        check(f"no lo confunde con alfabeto raro: {t[:28]!r}",
              motivo != "tiene un carácter de otro alfabeto", motivo)

    print()
    if failures:
        print(f"  {len(failures)} fallas: {failures}\n")
        return 1
    print("  Todo en orden.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())