r"""¿En qué se va el tiempo de cada dictado?

Hasta la version 2 del esquema solo se guardaba la latencia total, asi que
cualquier intento de optimizar era una conjetura. Esto desglosa las etapas con
datos reales, no con estimaciones.

    .venv\Scripts\python.exe tools\tiempos.py
"""

from __future__ import annotations

import sys

from dilo.store.db import Store, ruta_db


def barra(fraccion: float, ancho: int = 26) -> str:
    lleno = int(round(fraccion * ancho))
    return "#" * lleno + "." * (ancho - lleno)


def main() -> int:
    if not ruta_db().exists():
        print("\n  Todavia no hay historial. Usa Dilo y vuelve.\n")
        return 0
    store = Store()
    try:
        store.migrar()
        filas = store._conn().execute(
            """SELECT * FROM dictados
               WHERE t_asr_ms > 0 ORDER BY id DESC LIMIT 60"""
        ).fetchall()
    except Exception as exc:
        print(f"\n  No pude leer el historial: {exc}\n")
        return 1

    if not filas:
        print("\n  Aun no hay dictados con desglose por etapa.")
        print("  Se empieza a registrar a partir de ahora: dicta unas cuantas")
        print("  veces con la version nueva y vuelve.\n")
        return 0

    etapas = [("soltar tecla", "t_captura_ms"),
              ("codificar", "t_encode_ms"), ("ASR (red)", "t_asr_ms"),
              ("pulido", "t_pulido_ms"), ("inyectar", "t_inyectar_ms"),
              ("otros", "t_otros_ms")]
    medias = {n: sum(f[c] for f in filas) / len(filas) for n, c in etapas}
    total = sum(medias.values()) or 1.0

    print(f"\n  {'=' * 58}")
    print(f"  EN QUE SE VA EL TIEMPO   ({len(filas)} dictados)")
    print(f"  {'=' * 58}")
    for nombre, _col in etapas:
        ms = medias[nombre]
        print(f"  {nombre:<12} {ms:7.0f} ms  {barra(ms / total)} {ms/total*100:4.1f}%")
    print(f"  {'-' * 58}")
    print(f"  {'TOTAL':<12} {total:7.0f} ms")

    audios = [f["audio_s"] for f in filas]
    print(f"\n  audio medio {sum(audios)/len(audios):.1f} s")

    lat = sorted(f["latencia_s"] for f in filas)
    def pct(p):
        return lat[min(len(lat) - 1, int(len(lat) * p))]
    print(f"  latencia   p50 {pct(0.5):.2f} s   p90 {pct(0.9):.2f} s   "
          f"max {lat[-1]:.2f} s")

    print("\n  Los peores:")
    for f in sorted(filas, key=lambda x: -x["latencia_s"])[:5]:
        print(f"    {f['latencia_s']:5.2f} s  audio {f['audio_s']:5.1f} s  "
              f"asr {f['t_asr_ms']:5.0f}  pulido {f['t_pulido_ms']:5.0f}  "
              f"cod {f['t_encode_ms']:4.0f}  iny {f['t_inyectar_ms']:4.0f}")
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
