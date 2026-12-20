"""Bateria completa de la etapa de abreviaturas literales.

Tres bloques:
  A. las 29 pruebas originales del diseno
  B. los cuatro fallos que encontro el esceptico, mas los tres menores
  C. la pasada sobre los 36 textos reales de dilo.db

Lo que de verdad se prueba aqui son los bordes: el punto que no se duplica, la
mayuscula que sobrevive, la tilde opcional, y sobre todo que la etapa no toque
NADA que no sea una regla declarada. Un falso positivo aqui no cuesta latencia
(no hay red), cuesta texto corrompido en el documento de alguien.

Y al final, la prueba que manda: que meter abreviaturas no aumente ni en uno el
numero de llamadas de pulido.
"""

import re
import sqlite3
import sys
import time
import timeit
import tomllib

sys.path.insert(0, "src")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# Del modulo QUE SE INSTALA. La primera version de este archivo apuntaba a una
# copia en una carpeta temporal, asi que las 53 comprobaciones pasaban aunque
# el modulo del repo estuviera roto o borrado.
from dilo.format.literales import (Abreviatura, Reglas,          # noqa: E402
                                   aplicar, compilar,
                                   mayuscula_inicial)
from dilo.format.gate import necesita_pulido                     # noqa: E402
from dilo.store.db import ruta_db                                # noqa: E402

fallos = []


def check(etiqueta, obtenido, esperado):
    ok = obtenido == esperado
    print(f"  {'[ok]  ' if ok else '[FALLA]'} {etiqueta}")
    if not ok:
        print(f"          esperaba: {esperado!r}")
        print(f"          obtuvo  : {obtenido!r}")
        fallos.append(etiqueta)


def check_cond(etiqueta, cond, detalle=""):
    print(f"  {'[ok]  ' if cond else '[FALLA]'} {etiqueta}{'  — ' + detalle if detalle else ''}")
    if not cond:
        fallos.append(etiqueta)


# El texto real del usuario, sacado de su base de datos (dilo.db, tabla
# dictados). El pulido lo devolvio identico: crudo == final.
REAL = ("Actualmente, para ver los totales de las facturas de facturado, "
        "pagado, etcétera, solo se pueden ver en la moneda principal y esto "
        "debería cambiarse si hay una organización multimoneda.")
REAL_OK = ("Actualmente, para ver los totales de las facturas de facturado, "
           "pagado, etc., solo se pueden ver en la moneda principal y esto "
           "debería cambiarse si hay una organización multimoneda.")

# Lo que el usuario declararia en diccionario.toml. Se parsea de verdad, para
# probar tambien que la sintaxis propuesta es TOML valido.
TOML = """
[[abreviatura]]
digo = "por ejemplo"
escribe = "p. ej."

[[abreviatura]]
digo = "estados unidos"
escribe = "EE. UU."

[[abreviatura]]
digo = "kilómetros"
escribe = "km"
"""


# Las 13 frases telegraficas de un gestor de tareas que refutaron el detector heuristico
# de la ronda anterior. Estan perfectas tal cual, y hoy cuestan 0 ms.
TELEGRAFICAS = [
    "Página web de tienda online página web de blog corporativo.",
    "Reunión con Ana el lunes reunión con Luis el martes.",
    "Presupuesto para el cliente nuevo presupuesto para el cliente antiguo.",
    "Correo para Ana correo para Luis.",
    "Diseño horizontal mapa mental diseño vertical mapa mental.",
    "Historial de tiempos historial de palabras historial de costos.",
    "Llamar al banco mañana llamar al contador el viernes.",
    "Mapa mental en inglés mapa mental en español.",
    "Factura de agosto pendiente factura de septiembre enviada.",
    "Copia de seguridad diaria copia de seguridad semanal.",
    "Cambiar el color del botón cambiar el tamaño del botón.",
    "Uno para ti uno para mí.",
    "Necesito el informe de ventas informe de gastos informe de nómina.",
]


def del_toml(texto):
    """Replica del lector que iria en dictionary.cargar()."""
    datos = tomllib.loads(texto)
    reglas = []
    for a in datos.get("abreviatura", []):
        digo = str(a.get("digo", "")).strip()
        if digo:
            reglas.append(Abreviatura(
                digo,
                str(a.get("escribe", "")).strip(),
                tuple(str(p).strip() for p in a.get("no_tras", []) if str(p).strip()),
            ))
    return reglas


def bloque_a():
    print()
    print("  --- A. solo la regla de fabrica: etcétera -> etc. ---")
    r = compilar([])

    # 1. El caso real del usuario.
    check("1. el dictado real de su base de datos", aplicar(REAL, r), REAL_OK)

    # 1b. Doblado al final, que es como lo dice de verdad. Salido de una
    # captura suya: dos abreviaturas, no una fusion ni un punto de mas.
    check("1b. «etcétera, etcétera» doblado",
          aplicar("Ya sabes todas las instrucciones, etcétera, etcétera.", r),
          "Ya sabes todas las instrucciones, etc., etc.")

    # 2. Final de frase: el punto de la abreviatura ES el de la frase.
    check("2. final de frase, sin punto duplicado",
          aplicar("Compramos pan, leche, etcétera.", r),
          "Compramos pan, leche, etc.")

    # 3. Principio de frase: la mayuscula sobrevive.
    check("3. principio de frase conserva la mayúscula",
          aplicar("Etcétera, ya me entiendes.", r),
          "Etc., ya me entiendes.")

    # 4. El reconocedor no siempre pone la tilde.
    check("4. sin tilde casa igual",
          aplicar("pan, leche, etcetera.", r), "pan, leche, etc.")

    # 5. Seguido de coma.
    check("5. seguido de coma: «etc., y luego»",
          aplicar("cosas, etcétera, y luego lo demás.", r),
          "cosas, etc., y luego lo demás.")

    # 6. No tocar el interior ni los derivados de otra palabra.
    check("6a. no toca el plural «etcéteras»",
          aplicar("los etcéteras del contrato.", r), "los etcéteras del contrato.")
    check("6b. no toca dentro de otra palabra",
          aplicar("un abcetcétera raro y etcéteramente.", r),
          "un abcetcétera raro y etcéteramente.")

    # 7. El texto ya venia abreviado del pulido: no hay nada que hacer.
    check("7. ya venía «etc.» del pulido: intacto",
          aplicar("pan, leche, etc., y ya.", r), "pan, leche, etc., y ya.")

    # 8. Idempotencia: pasarlo dos veces da lo mismo.
    una = aplicar(REAL, r)
    check("8. idempotente: aplicarlo dos veces no cambia nada", aplicar(una, r), una)

    # 9. Puntos suspensivos: se absorbe uno y siguen siendo tres.
    check("9. puntos suspensivos siguen siendo tres",
          aplicar("y etcétera... ya veremos.", r), "y etc... ya veremos.")

    # 10. El caracter … es uno solo, no tres puntos.
    check("10. carácter «…» no genera «etc.…»",
          aplicar("y etcétera… ya veremos.", r), "y etc… ya veremos.")

    # 11. Todo en mayusculas.
    check("11. TODO EN MAYÚSCULAS",
          aplicar("PAN, LECHE, ETCÉTERA.", r), "PAN, LECHE, ETC.")

    # 12. Sin puntuacion detras: la abreviatura pone su propio punto.
    check("12. sin puntuación detrás, pone su punto",
          aplicar("de facturado, pagado, etcétera", r),
          "de facturado, pagado, etc.")

    # 13. Interrogacion: el punto de la abreviatura se conserva (regla RAE).
    check("13. dentro de una pregunta",
          aplicar("¿Y etcétera?", r), "¿Y etc.?")

    print()
    print("  --- A. con las reglas del usuario, leidas de TOML ---")
    ru = compilar(del_toml(TOML))

    # 14. Regla de varias palabras, con la caja trasladada.
    check("14. varias palabras: «Por ejemplo» -> «P. ej.»",
          aplicar("Por ejemplo, esto de aquí.", ru), "P. ej., esto de aquí.")
    check("15. tolera espacios de más entre palabras",
          aplicar("mira, por  ejemplo, esto.", ru), "mira, p. ej., esto.")

    # 16. Si el autor puso mayusculas en `escribe`, mandan las suyas.
    check("16. «escribe» con mayúsculas propias se respeta tal cual",
          aplicar("vive en estados unidos.", ru), "vive en EE. UU.")
    check("17. y no se convierte en título por ir al principio",
          aplicar("Estados Unidos es grande.", ru), "EE. UU. es grande.")

    # 18. Reemplazo que NO acaba en punto: la puntuacion se reemite entera.
    check("18. reemplazo sin punto reemite la puntuación",
          aplicar("son treinta kilómetros. Nada más.", ru),
          "son treinta km. Nada más.")

    # 19. La regla de fabrica sigue viva junto a las del usuario.
    check("19. la regla de fábrica convive con las del usuario",
          aplicar("por ejemplo pan, leche, etcétera.", ru),
          "p. ej. pan, leche, etc.")

    # 20. Desactivar una regla de fabrica sin tocar codigo.
    rd = compilar(del_toml('[[abreviatura]]\ndigo = "etcétera"\nescribe = ""\n'))
    check("20. «escribe = \"\"» desactiva la regla de fábrica",
          aplicar("pan, leche, etcétera.", rd), "pan, leche, etcétera.")
    check_cond("21. sin ninguna regla viva, compilar() devuelve None", rd is None)
    check("22. y aplicar() con None devuelve el texto tal cual",
          aplicar("pan, leche, etcétera.", None), "pan, leche, etcétera.")

    # 23. Una regla que se contiene a si misma no puede entrar en bucle:
    #     una sola pasada, la salida no se vuelve a leer.
    rp = compilar([Abreviatura("etc", "etc.")])
    t0 = time.perf_counter()
    salida = aplicar("dijo etc y luego etcétera.", rp)
    tarda = time.perf_counter() - t0
    check("23. regla que se contiene a sí misma: una pasada, sin bucle",
          salida, "dijo etc. y luego etc.")
    check_cond("24. y termina de inmediato", tarda < 0.01, f"{tarda*1000:.3f} ms")

    # 25. El usuario puede sobreescribir la regla de fabrica.
    rs = compilar([Abreviatura("etcetera", "etc")])
    check("25. el usuario puede pisar la regla de fábrica (sin punto)",
          aplicar("pan, leche, etcétera.", rs), "pan, leche, etc.")

    print()
    print("  --- A. la restriccion que manda: latencia ---")

    # 26. LO IMPORTANTE. El filtro tiene que seguir saltandose este dictado.
    #     Si «etcétera» fuese un alias del diccionario, aqui saldria True y ese
    #     dictado pasaria a costar ~600 ms de red que hoy no cuesta.
    hace, motivo = necesita_pulido(REAL)
    check_cond("26. el dictado real SIGUE saltándose el pulido", not hace,
               f"necesita_pulido dijo {motivo!r}")

    hace_mal, motivo_mal = necesita_pulido(REAL, ["etcétera"])
    check_cond("27. y como alias del diccionario SÍ forzaría la llamada",
               hace_mal, f"{motivo_mal!r} — por eso no va en [[termino]]")

    # 28. Coste medido de la etapa entera sobre el texto real.
    n = 20000
    seg = timeit.timeit(lambda: aplicar(REAL, ru), number=n) / n
    seg_compilar = timeit.timeit(lambda: compilar(del_toml(TOML)), number=200) / 200
    check_cond("28. coste por dictado despreciable", seg * 1000 < 0.5,
               f"{seg*1e6:.1f} µs sobre {len(REAL)} caracteres")
    check_cond("29. compilar (una vez, al arrancar) es despreciable",
               seg_compilar * 1000 < 20, f"{seg_compilar*1000:.3f} ms")
    return seg, ru


def bloque_b():
    print()
    print("  --- B. los cuatro fallos que refuto el escéptico ---")
    r = compilar([])
    ru = compilar(del_toml(TOML))

    # 30 (fallo 7.1). «etcétera» tambien es sustantivo.
    check("30a. sustantivo: «un largo etcétera» NO se abrevia",
          aplicar("Y así un largo etcétera.", r), "Y así un largo etcétera.")
    check("30b. cualquier determinante delante lo desactiva",
          aplicar("Ese etcétera sobra. El etcétera final.", r),
          "Ese etcétera sobra. El etcétera final.")
    check("30c. y la coletilla de siempre se sigue abreviando",
          aplicar("pan, leche, etcétera.", r), "pan, leche, etc.")
    check("30d. determinante con tilde o mayúscula también bloquea",
          aplicar("Un etcétera más.", r), "Un etcétera más.")
    check("30e. «etcétera» tras una palabra cualquiera sí se abrevia",
          aplicar("dijo etcétera.", r), "dijo etc.")
    rh = compilar([Abreviatura("etcétera", "etc.")])
    check("30f. el bloqueo sobrevive a que el usuario pise la regla",
          aplicar("Y así un largo etcétera.", rh), "Y así un largo etcétera.")
    rn = compilar(del_toml('[[abreviatura]]\ndigo = "etcétera"\n'
                           'escribe = "etc."\nno_tras = []\n'))
    check_cond("30g. el TOML puede declarar su propio «no_tras»",
               aplicar("cerca del banco norte etcétera.", rn)
               == "cerca del banco norte etc.")

    # 31 (fallo 7.2). El salto de linea no se pierde.
    check("31a. salto de línea dentro de la regla: no se toca nada",
          aplicar("Dilo por\nejemplo.", ru), "Dilo por\nejemplo.")
    check("31b. dos renglones de una lista siguen siendo dos",
          aplicar("mapa mental por\nejemplo mapa mental.", ru),
          "mapa mental por\nejemplo mapa mental.")
    check("31c. con \\r\\n tampoco",
          aplicar("Dilo por\r\nejemplo.", ru), "Dilo por\r\nejemplo.")
    check("31d. y en la misma línea sí se abrevia",
          aplicar("Dilo por ejemplo.", ru), "Dilo p. ej.")

    # 32 (fallo 7.3). La n y la c no son acentos.
    ran = compilar([Abreviatura("anos", "AÑOS-MAL")])
    check("32a. una regla con «anos» NO reescribe «años»",
          aplicar("hace muchos años.", ran), "hace muchos años.")
    check("32b. y sí reescribe «anos»",
          aplicar("hace muchos anos.", ran), "hace muchos AÑOS-MAL.")
    rny = compilar([Abreviatura("años", "a.")])
    check("32c. al revés sí: una regla con «años» acepta «anos»",
          aplicar("hace muchos anos.", rny), "hace muchos a.")
    rce = compilar([Abreviatura("caza", "CAZA")])
    check("32d. la c tampoco se traga la ç",
          aplicar("una força bruta y una caza.", rce),
          "una força bruta y una CAZA.")
    check("32e. la ñ de un texto real no se toca (regla de fábrica)",
          aplicar("mañana año español niño.", compilar([])),
          "mañana año español niño.")

    # 33 (fallo 7.4). compilar() ya no pierde reglas.
    rr = compilar([Abreviatura("año", "AA"), Abreviatura("ano", "BB")])
    check_cond("33a. «año» y «ano» son dos reglas, no una",
               len(rr.reglas) == 3, f"{len(rr.reglas)} reglas vivas: "
               f"{[x.digo for x in rr.reglas]}")
    check("33b. y cada una hace lo suyo",
          aplicar("un año y un ano.", rr), "un AA y un BB.")
    rc = compilar([Abreviatura("ETCÉTERA", "ETC.")])
    check_cond("33c. la caja sí sigue plegando: «ETCÉTERA» pisa «etcétera»",
               len(rc.reglas) == 1, f"{[x.digo for x in rc.reglas]}")

    print()
    print("  --- B. los tres menores ---")

    # 34. Punto duplicado con comilla intercalada.
    check("34a. comilla entre la palabra y el punto: sin punto duplicado",
          aplicar('Dijo "etcétera".', r), 'Dijo "etc."')
    check("34b. comillas latinas igual",
          aplicar("Dijo «etcétera».", r), "Dijo «etc.»")
    check("34c. pero el paréntesis NO funde: su punto es el de fuera",
          aplicar("(pan, leche, etcétera).", r), "(pan, leche, etc.).")
    check("34d. comilla sin punto detrás no inventa nada raro",
          aplicar('Dijo "etcétera" y se fue.', r), 'Dijo "etc." y se fue.')

    # 35. Reglas([]) ya no genera una alternancia vacia.
    try:
        Reglas([])
        vacia_falla = False
        detalle = "no lanzó nada"
    except ValueError as exc:
        vacia_falla = True
        detalle = f"ValueError: {exc}"
    check_cond("35. Reglas([]) falla al construirse, no en silencio",
               vacia_falla, detalle)

    # 36. Una regla de un caracter se descarta CON aviso.
    avisos = []
    r1 = compilar([Abreviatura("q", "que")], aviso=avisos.append)
    check_cond("36a. regla de 1 carácter descartada", len(r1.reglas) == 1,
               f"{[x.digo for x in r1.reglas]}")
    check_cond("36b. y avisada, no en silencio", len(avisos) == 1,
               avisos[0] if avisos else "sin aviso")
    check("36c. el texto no se toca",
          aplicar("q tal, q pasa.", r1), "q tal, q pasa.")


def bloque_c():
    print()
    print("  --- C. todos los textos reales de dilo.db ---")
    ruta = ruta_db()
    if not ruta.exists():
        # Un equipo recién instalado (el Mac, por ejemplo) aún no tiene
        # dictados: no hay textos reales que repasar.
        print(f"  (se salta: no existe {ruta.name} en este equipo)")
        return
    con = sqlite3.connect(f"file:{ruta.as_posix()}?mode=ro", uri=True)
    try:
        filas = con.execute(
            "SELECT id, crudo, final FROM dictados ORDER BY id").fetchall()
    finally:
        con.close()

    r = compilar([])
    # Lo que la regla DEBE tocar: «etcétera» suelto (con o sin tilde) que no
    # vaya detrás de un determinante.
    suelto = re.compile(r"(?<!\w)[eé]tc[eé]tera(?!\w)", re.IGNORECASE)
    tras_det = re.compile(
        r"(?<!\w)(?:un|una|el|la|los|las|ese|este|aquel|largo|mismo|otro|gran)"
        r"\s+[eé]tc[eé]tera(?!\w)", re.IGNORECASE)

    cambiados, esperados, mal = [], [], []
    for id_, crudo, final in filas:
        texto = final or ""
        salida = aplicar(texto, r)
        debia = bool(suelto.search(texto)) and not tras_det.search(texto)
        if salida != texto:
            cambiados.append((id_, texto, salida))
        if debia:
            esperados.append(id_)
        if (salida != texto) != debia:
            mal.append((id_, texto, salida))
        # Y la etapa tiene que ser idempotente sobre datos reales.
        if aplicar(salida, r) != salida:
            mal.append((id_, "NO IDEMPOTENTE", salida))

    print(f"  {len(filas)} filas leídas de {ruta.name} (solo lectura)")
    check_cond("37. solo cambian los que contienen «etcétera»", not mal,
               f"{len(cambiados)} cambiados, {len(esperados)} esperados")
    for id_, antes, despues in cambiados:
        print(f"       id {id_}:")
        print(f"         antes : {antes}")
        print(f"         ahora : {despues}")
    if mal:
        for id_, antes, despues in mal:
            print(f"       [FALLA] id {id_}: {antes!r} -> {despues!r}")

    # 38. Las 13 frases telegraficas de un gestor de tareas: son SUYAS, estan perfectas,
    #     hoy cuestan 0 ms porque el filtro las salta, y el detector heuristico
    #     de la ronda anterior disparaba en las 13. Esta etapa no puede tocar
    #     ni una.
    tocadas = [t for t in TELEGRAFICAS if aplicar(t, r) != t]
    check_cond("38. las 13 frases telegráficas de un gestor de tareas, intactas",
               not tocadas, f"{len(TELEGRAFICAS) - len(tocadas)}/"
               f"{len(TELEGRAFICAS)} sin tocar")
    for t in tocadas:
        print(f"       [FALLA] {t!r} -> {aplicar(t, r)!r}")

    # 39. Y la decision del filtro no se mueve para NINGUNO: misma respuesta
    #     dictado a dictado, no solo el mismo total.
    antes = [necesita_pulido(f[2] or "")[0] for f in filas]
    despues = [necesita_pulido(aplicar(f[2] or "", r))[0] for f in filas]
    movidos = [f[0] for f, a, d in zip(filas, antes, despues) if a != d]
    check_cond("39. la etapa no añade ni una llamada de pulido", not movidos,
               f"{sum(antes)}/{len(filas)} pedían pulido antes y "
               f"{sum(despues)}/{len(filas)} después"
               + (f"; se movieron los ids {movidos}" if movidos else ""))


def main():
    seg, _ru = bloque_a()
    bloque_b()
    bloque_c()

    print()
    print(f"  Referencia: una llamada de pulido son ~600000 µs. "
          f"Esta etapa son {seg*1e6:.1f} µs, {600000/(seg*1e6):,.0f} veces menos.")

    print("  --- D. la mayuscula que arrastra un termino del diccionario ---")
    T = ["bro", "spanglish", "voy a"]
    check("capitaliza el termino que abre el dictado",
          mayuscula_inicial("bro, te paso esto.", T), "Bro, te paso esto.")
    check("no toca lo que ya venia bien",
          mayuscula_inicial("Bro, te paso esto.", T), "Bro, te paso esto.")
    check("no toca el termino en mitad de frase",
          mayuscula_inicial("todo bien, bro.", T), "todo bien, bro.")
    # Lo importante: que NO sea un "capitaliza siempre". Un comando dictado a
    # una terminal o un identificador se destrozarian.
    check("no toca una palabra que no es termino",
          mayuscula_inicial("npm install express", T), "npm install express")
    check("no toca camelCase", mayuscula_inicial("iPhone nuevo", T), "iPhone nuevo")
    check("sin terminos no hace nada", mayuscula_inicial("bro, hola", []), "bro, hola")
    check("texto vacio no revienta", mayuscula_inicial("", T), "")
    print()
    if fallos:
        print(f"  {len(fallos)} fallas:")
        for f in fallos:
            print(f"    - {f}")
        print()
        return 1
    print("  Todo en orden.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
