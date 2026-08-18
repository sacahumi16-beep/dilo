"""Fechas dictadas en palabras -> cifras.

Lo que se prueba aquí no es solo que convierta: es que NO convierta. Una hora,
una cantidad o un año suelto que se volvieran una fecha meterían un dato falso
en el documento de alguien, y eso es peor que dejar la fecha en palabras.
"""

import sys

sys.path.insert(0, "src")

from dilo.format.fechas import DIA_MES_ANIO, MES_DIA_ANIO, aplicar

failures = []


def check(label, cond, detail=""):
    print(f"  {'[ok]  ' if cond else '[FALLA]'} {label}{'  — ' + detail if detail else ''}")
    if not cond:
        failures.append(label)


# (entrada, esperado). esperado None = no se toca ni un carácter.
CASOS = [
    # --- el caso que lo motivó, salido de una captura del usuario ---
    ("Date: Eighteen of August of two thousand twenty-six.", "Date: 18/08/2026."),
    ("Date: eighteenth of August of two thousand twenty-six.", "Date: 18/08/2026."),
    # --- español ---
    ("La reunión es el cinco de septiembre de dos mil veinticinco.",
     "La reunión es el 05/09/2025."),
    ("El primero de agosto de dos mil veinticuatro.", "El 01/08/2024."),
    ("veintiséis de diciembre", "26/12"),
    ("treinta y uno de octubre de dos mil treinta", "31/10/2030"),
    ("18 de agosto de 2026", "18/08/2026"),
    # Sin año no se inventa uno.
    ("Nos vemos el tres de marzo.", "Nos vemos el 03/03."),
    # --- inglés, que es donde el pulido no llegaba ---
    ("The deadline is the third of March of two thousand twenty-five.",
     "The deadline is the 03/03/2025."),
    ("August eighteenth, two thousand twenty-six", "18/08/2026"),
    ("twenty six of August of two thousand twenty five", "26/08/2025"),
    # Sin tilde y con espacio en vez de guion: el reconocedor alterna las dos.
    ("veintiseis de diciembre de dos mil veintiseis", "26/12/2026"),
    # --- lo que NO se toca ---
    ("Quedamos a las cinco y media de la tarde.", None),
    ("Son las tres de la tarde.", None),
    ("En los años noventa costaba veinte mil pesos.", None),
    ("El informe cubre el año dos mil veinticuatro completo.", None),
    ("Necesito veinte euros para el café.", None),
    ("I deployed the endpoint and the build failed.", None),
    ("Mayo fue un mes complicado.", None),
    ("Hay que revisar el plan de marzo con calma.", None),
    ("Le hice deploy al endpoint de staging.", None),
    # Un día imposible no es una fecha.
    ("Cuarenta de agosto", None),
]


def main():
    print()
    for entrada, esperado in CASOS:
        sale = aplicar(entrada)
        objetivo = entrada if esperado is None else esperado
        etiqueta = ("no toca" if esperado is None else "convierte")
        check(f"{etiqueta}: {entrada[:52]!r}", sale == objetivo,
              "" if sale == objetivo else f"salió {sale!r}")

    # El formato es una preferencia, no una verdad: hay que poder cambiarlo.
    check("respeta mm/dd/aaaa cuando se pide",
          aplicar("Date: Eighteen of August of two thousand twenty-six.",
                  MES_DIA_ANIO) == "Date: 08/18/2026.",
          aplicar("Date: Eighteen of August of two thousand twenty-six.",
                  MES_DIA_ANIO))

    # Idempotente: pasarlo dos veces no vuelve a tocar lo ya convertido.
    una = aplicar("El cinco de septiembre de dos mil veinticinco.")
    check("idempotente", aplicar(una) == una, una)

    # Coste: es la razón de que esto viva aquí y no en el pulido.
    import time
    t = "La reunión es el cinco de septiembre de dos mil veinticinco. " * 4
    t0 = time.perf_counter()
    for _ in range(200):
        aplicar(t)
    us = (time.perf_counter() - t0) / 200 * 1e6
    check("coste despreciable", us < 2000, f"{us:.0f} µs")

    # Y sobre los textos reales: solo debe cambiar lo que lleva fecha.
    try:
        import sqlite3
        from dilo.store.db import ruta_db
        if ruta_db().exists():
            conn = sqlite3.connect(f"file:{ruta_db()}?mode=ro", uri=True)
            reales = [r[0] for r in conn.execute("SELECT final FROM dictados")
                      if (r[0] or "").strip()]
            conn.close()
            tocados = [t for t in reales if aplicar(t) != t]
            sin_mes = [t for t in tocados
                       if not any(m in t.lower() for m in
                                  ("enero", "febrero", "marzo", "abril", "mayo",
                                   "junio", "julio", "agosto", "septiembre",
                                   "octubre", "noviembre", "diciembre",
                                   "january", "february", "march", "april",
                                   "june", "july", "august", "september",
                                   "october", "november", "december"))]
            check(f"sobre {len(reales)} dictados reales, solo toca los que "
                  f"nombran un mes", not sin_mes,
                  f"{len(tocados)} cambiados" + (f", sospechoso: {sin_mes[0][:60]!r}"
                                                 if sin_mes else ""))
    except Exception as exc:
        print(f"  (sin base de datos: {exc})")

    print()
    if failures:
        print(f"  {len(failures)} fallas: {failures}\n")
        return 1
    print("  Todo en orden.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
