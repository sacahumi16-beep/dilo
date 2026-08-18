"""Muestra el orbe recorriendo sus estados, sin tocar teclado ni red.

    .venv\\Scripts\\python.exe tools\\test_orb.py
"""

import math
import sys
import time

from dilo.output.overlay import Overlay


def main() -> int:
    orb = Overlay(enabled=True)
    orb.start()
    if orb.error:
        print(f"  El orbe no se pudo crear: {orb.error}")
        return 1
    print("\n  Mira la parte de abajo de la pantalla, al centro.\n")

    print("  1/4  grabando (el anillo reacciona al 'volumen')")
    orb.set_state("recording")
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < 4.0:
        # Nivel simulado, como si alguien hablara.
        t = time.perf_counter() - t0
        orb.set_level(max(0.0, 0.5 + 0.5 * math.sin(t * 5)) * 0.8)
        time.sleep(0.03)

    print("  2/4  procesando (arco giratorio)")
    orb.set_state("processing")
    time.sleep(3.0)

    print("  3/4  listo (verde, se oculta solo)")
    orb.set_state("done", hold_s=1.2)
    time.sleep(2.0)

    print("  4/4  error (rojo, se oculta solo)")
    orb.set_state("error", hold_s=1.5)
    time.sleep(2.5)

    orb.stop()
    print("\n  Si viste el orbe en los cuatro estados, funciona.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
