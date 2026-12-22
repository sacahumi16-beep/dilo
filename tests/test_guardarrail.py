"""El pulido puede reescribir, no borrar.

Dos familias de pruebas, y la segunda importa más que la primera:

  * que CACE las pérdidas — si el pulido se come una palabra, se descarta y se
    inyecta el crudo. Perder una palabra es el fallo invisible: nadie relee lo
    que acaba de dictar.
  * que NO rechace pulidos buenos — un falso rechazo deja al usuario con texto
    sin puntuar. Cada caso de aquí abajo salió de un rechazo falso real,
    encontrado ejecutando el modelo contra los dictados guardados.
"""

import sys

sys.path.insert(0, "src")

from dilo.format.pipeline import Formatter

perdio = Formatter._perdio_contenido
failures = []


def check(label, cond, detail=""):
    print(f"  {'[ok]  ' if cond else '[FALLA]'} {label}{'  — ' + detail if detail else ''}")
    if not cond:
        failures.append(label)


DIC = ["bro (se oye como: Bruno, Brow, Brom) — es una muletilla",
       "voy a (se oye como: va a)",
       "OpenRouter (se oye como: open router)"]
SNIP = ['"mi correo" significa: alguien@ejemplo.com']

# (etiqueta, crudo, pulido, debe_rechazar)
CASOS = [
    # --- pérdidas que hay que cazar ---
    ("borra el vocativo del diccionario",
     "Bro necesito toda la información para el mapa mental",
     "Necesito toda la información para el mapa mental.", True),
    ("borra un ítem de una lista",
     "Reunión con Ana el lunes reunión con Luis el martes",
     "Reunión con Luis el martes.", True),
    ("borra un sustantivo suelto",
     "te paso el documento que necesito que revises hoy",
     "Te paso lo que necesito que revises hoy.", True),
    ("borra el «no», que invierte el sentido",
     "eso no me parece bien para nada",
     "Eso me parece bien.", True),
    ("borra una palabra en un dictado en inglés",
     "the paper refers to the friction concept on physics",
     "The paper is about the concept on physics.", True),
    # PUNTO CIEGO CONOCIDO, no es un descuido: las palabras funcionales estan
    # exentas, asi que borrar un "and" o un "the" inicial no se caza. Meterlas
    # en la proteccion dispara rechazos falsos constantemente, porque el pulido
    # une y parte frases y ahi los conectores bailan por diseno.
    ("no caza un conector suelto, y es a proposito",
     "and I think this will be very useful for the team",
     "I think this will be very useful for the team.", False),

    # --- pulidos buenos que NO se pueden rechazar ---
    ("pone el apóstrofo inglés",
     "i dont think thats the right approach",
     "I don't think that's the right approach.", False),
    ("aplica los signos dictados",
     "cuanto cuesta el plan pro signo de interrogacion",
     "¿Cuánto cuesta el plan pro?", False),
    ("aplica «nueva línea»",
     "hola Ana nueva línea te mando el informe mañana",
     "Hola Ana\nTe mando el informe mañana.", False),
    ("aplica «abre comillas»",
     "él dijo abre comillas no pienso ir cierra comillas y colgó",
     "Él dijo: «no pienso ir» y colgó.", False),
    ("quita el tartamudeo",
     "qui quiero que revises el pipeline",
     "Quiero que revises el pipeline.", False),
    ("quita muletillas de la regla 2",
     "osea que el deploy falló otra vez",
     "El deploy falló otra vez.", False),
    ("quita «tipo» como relleno",
     "necesito tipo tres días más para esto",
     "Necesito tres días más para esto.", False),
    ("corrige una palabra mal oída del diccionario",
     "Brow está muy bien, acuérdate del inglés",
     "Bro, está muy bien, acuérdate del inglés.", False),
    ("aplica la corrección «va a» -> «voy a»",
     "Bro te va a pasar por aquí",
     "Bro, te voy a pasar por aquí.", False),
    ("«a el» -> «al» no es una pérdida",
     "te paso el enlace a el archivo que estamos trabajando",
     "Te paso el enlace al archivo que estamos trabajando.", False),
    ("conjuga sin que parezca borrado",
     "las facturas se deberia de poder ver por moneda",
     "Las facturas se deberían poder ver por moneda.", False),
    ("expande un snippet",
     "escríbele a mi correo cuando puedas",
     "Escríbele a alguien@ejemplo.com cuando puedas.", False),
    ("resuelve una autocorrección hablada",
     "mándale el reporte el martes eh no perdón el miércoles",
     "Mándale el reporte el miércoles.", False),
    ("resuelve una autocorrección con «digo» (caso real del usuario)",
     "es importante que el sistema no configure digo no confunda a JSON con Jason",
     "Es importante que el sistema no confunda a JSON con Jason.", False),
    ("quita el «mejor» que remata la corrección (caso real del usuario)",
     "ok pero perfecto mándala el lunes bueno perdón mándala el martes mejor y además de eso revisa el log",
     "Ok, perfecto. Mándala el martes y, además de eso, revisa el log.", False),
    ("resuelve una autocorrección con «más bien» (caso real del usuario)",
     "sí necesitamos saber sobre cómo o más bien sobre qué se va a construir el tablero",
     "Sí necesitamos saber sobre qué se va a construir el tablero.", False),
    ("«más bien» no tapa una palabra perdida lejos de él",
     "el tablero de ventas es más bien caro",
     "Es más bien caro.", True),
    ("«digo» no tapa una palabra perdida lejos de él",
     "el informe de ventas lo reviso mañana y te digo",
     "Lo reviso mañana y te digo.", True),
    ("marcadores de discurso propios del usuario",
     "mira listo ahorita te paso los archivos que pediste",
     "Te paso los archivos que pediste.", False),
    ("quita una repetición sin que cuente como pérdida",
     "quiero quiero decir que el proyecto va bien",
     "Quiero decir que el proyecto va bien.", False),
]


def main():
    print()
    for etiqueta, crudo, pulido, debe in CASOS:
        motivo = perdio(crudo, pulido, DIC, SNIP)
        ok = bool(motivo) == debe
        check(f"{'caza' if debe else 'acepta'}: {etiqueta}", ok,
              motivo if motivo else ("no lo cazó" if debe else ""))

    # Un texto sin cambios nunca puede rechazarse.
    t = "Esto ya venía perfectamente escrito."
    check("texto idéntico se acepta", not perdio(t, t, DIC, SNIP))

    # Coste: corre en cada dictado que se pule.
    import time
    largo = ("La reunión es el cinco de septiembre y necesito que revises "
             "el documento antes de que lo mande. ") * 8
    t0 = time.perf_counter()
    for _ in range(200):
        perdio(largo, largo.replace("necesito", "necesitaba"), DIC, SNIP)
    us = (time.perf_counter() - t0) / 200 * 1e6
    check("coste despreciable", us < 5000, f"{us:.0f} µs")

    print()
    if failures:
        print(f"  {len(failures)} fallas: {failures}\n")
        return 1
    print("  Todo en orden.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
