"""Cuánto llevas gastado y cuánto te estás ahorrando.

Lee el historial de SQLite. Se eligió una tabla en consola y no un HTML porque
son cinco líneas de información: abrir un navegador para eso sería peor.

    .venv\\Scripts\\python.exe tools\\costo.py
"""

from __future__ import annotations

import sys
from datetime import date, datetime, timedelta

from dilo.store.db import Store, ruta_db

WISPR_MENSUAL = 15.0


def franja(filas, desde: date) -> dict:
    total = {"dictados": 0, "palabras": 0, "audio_s": 0.0,
             "asr": 0.0, "pulido": 0.0}
    for f in filas:
        if date.fromisoformat(f["dia"]) >= desde:
            total["dictados"] += f["dictados"] or 0
            total["palabras"] += f["palabras"] or 0
            total["audio_s"] += f["audio_s"] or 0.0
            total["asr"] += f["costo_asr"] or 0.0
            total["pulido"] += f["costo_pulido"] or 0.0
    return total


def linea(nombre: str, t: dict) -> str:
    coste = t["asr"] + t["pulido"]
    return (f"  {nombre:<12}{t['dictados']:>9}{t['palabras']:>11}"
            f"{t['audio_s']/60:>10.0f}m{coste:>11.4f}")


def main() -> int:
    if not ruta_db().exists():
        print("\n  Todavía no hay historial. Usa Dilo y vuelve.\n")
        return 0

    store = Store()
    try:
        store.migrar()
    except Exception as exc:
        print(f"\n  No pude leer el historial: {exc}\n")
        return 1

    filas = store.resumen_costo(dias=365)
    if not filas:
        print("\n  El historial está vacío. Usa Dilo y vuelve.\n")
        return 0

    hoy = date.today()
    print("\n  " + "=" * 60)
    print("  GASTO DE DILO")
    print("  " + "=" * 60)
    print(f"  {'periodo':<12}{'dictados':>9}{'palabras':>11}{'audio':>11}{'dólares':>11}")
    print("  " + "-" * 60)
    print(linea("hoy", franja(filas, hoy)))
    print(linea("7 días", franja(filas, hoy - timedelta(days=7))))
    print(linea("30 días", franja(filas, hoy - timedelta(days=30))))
    print(linea("todo", franja(filas, date(1970, 1, 1))))

    mes = franja(filas, hoy - timedelta(days=30))
    coste_mes = mes["asr"] + mes["pulido"]
    print("\n  " + "-" * 60)
    print(f"  Últimos 30 días: ASR ${mes['asr']:.4f} · "
          f"pulido ${mes['pulido']:.4f} · total ${coste_mes:.4f}")

    if coste_mes > 0:
        veces = WISPR_MENSUAL / coste_mes
        print(f"  Wispr Flow te habría costado ${WISPR_MENSUAL:.2f} "
              f"— esto es {veces:.0f}× más barato.")
        print(f"  Ahorro en el mes: ${WISPR_MENSUAL - coste_mes:.2f}")

    # Tope gratis de Wispr Flow: 2.000 palabras por semana.
    semana = franja(filas, hoy - timedelta(days=7))
    if semana["palabras"]:
        print(f"\n  Esta semana llevas {semana['palabras']:,} palabras. "
              f"El plan gratis de Wispr Flow corta en 2.000.")

    print("\n  " + "-" * 60)
    print("  Últimos días con actividad:")
    for f in filas[:10]:
        c = (f["costo_asr"] or 0) + (f["costo_pulido"] or 0)
        print(f"    {f['dia']}   {f['dictados']:>4} dictados   "
              f"{f['palabras'] or 0:>6} palabras   ${c:.4f}")
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
