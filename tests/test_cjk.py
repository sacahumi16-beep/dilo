"""Las muletillas en chino del reconocedor no llegan al documento.

`qwen3-asr` rellena las vacilaciones con «嗯。» y compañía. Sobre 2.481
dictados reales, 45 los traían y 28 acabaron escritos. Los casos de aquí salen
de esos dictados. Sin red.
"""

import sys

sys.path.insert(0, "src")

from dilo.audio.encode import limpiar_cjk

failures = []


def check(label, cond, detail=""):
    print(f"  {'[ok]  ' if cond else '[FALLA]'} {label}{'  — ' + detail if detail else ''}")
    if not cond:
        failures.append(label)


CASOS = [
    # (entrada, salida esperada, descripción)
    ("嗯。 Hola bro, cómo estás?", "Hola bro, cómo estás?",
     "muletilla al principio"),
    ("Okay, bro. Lo primero es corregir el llamado a la acción, okay. 嗯。 porque "
     "por alguna razón el texto se pierde",
     "Okay, bro. Lo primero es corregir el llamado a la acción, okay. porque "
     "por alguna razón el texto se pierde",
     "muletilla en medio de una frase"),
    ("uh. 嗯。 She using the granular zinc", "uh. She using the granular zinc",
     "en inglés también"),
    ("Esto es así, 你懂？ y ya", "Esto es así, y ya",
     "una frase entera en chino en medio"),
    ("OK。", "OK.", "punto chino tras texto latino: se traduce, no se borra"),
    ("Sí，claro？", "Sí,claro?", "otra puntuación de ancho completo"),
    ("百度AI。", "", "más chino que latino: el dictado entero es ruido"),
    ("嗯。", "", "solo muletilla: queda vacío"),
    ("Texto normal, sin nada raro. ¿Bien?", "Texto normal, sin nada raro. ¿Bien?",
     "texto limpio intacto"),
    ("Café, niño, pingüino — «comillas» y 3 €", "Café, niño, pingüino — «comillas» y 3 €",
     "tildes, eñes y símbolos latinos intactos"),
]


def main():
    print()
    for entrada, esperado, desc in CASOS:
        salida, quitado = limpiar_cjk(entrada)
        check(desc, salida == esperado, f"{salida!r}")
        if entrada == esperado:
            check(f"  …y no reporta nada quitado", quitado == "", repr(quitado))
        else:
            check(f"  …y reporta lo quitado", quitado != "", repr(quitado))

    for entrada, _, _ in CASOS:
        una, _ = limpiar_cjk(entrada)
        dos, _ = limpiar_cjk(una)
        if una != dos:
            check("es idempotente", False, f"{entrada!r}: {una!r} -> {dos!r}")
            break
    else:
        check("es idempotente", True)

    print()
    if failures:
        print(f"  {len(failures)} fallas: {failures}\n")
        return 1
    print("  Todo en orden.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
