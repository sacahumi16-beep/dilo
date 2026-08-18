"""El orbe siguiendo al mouse entre monitores, en vivo.

Mueve el cursor de una pantalla a otra: el orbe debe saltar contigo y salir del
mismo tamaño físico en las dos, aunque tengan escalas distintas.

    .venv\\Scripts\\python.exe tools\\test_orb_monitores.py
"""

import ctypes
import sys
import time

from dilo import winapi as w
from dilo.output.overlay import SIZE_PX, Overlay


def monitor_bajo_cursor():
    pt = w.wintypes.POINT()
    w.user32.GetCursorPos(ctypes.byref(pt))
    hmon = w.user32.MonitorFromPoint(pt, w.MONITOR_DEFAULTTONEAREST)
    info = w.MONITORINFO()
    info.cbSize = ctypes.sizeof(w.MONITORINFO)
    w.user32.GetMonitorInfoW(hmon, ctypes.byref(info))
    dpi = w.wintypes.UINT(96)
    try:
        dy = w.wintypes.UINT()
        ctypes.windll.shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(dpi),
                                              ctypes.byref(dy))
    except Exception:
        pass
    r = info.rcWork
    return (r.left, r.top, r.right, r.bottom), dpi.value or 96


def main():
    w.set_dpi_awareness()
    # Reservamos el mismo nombre que la app: si Dilo está abierto, esta
    # herramienta no debe arrancar, o acabarías con dos orbes en pantalla.
    if not w.claim_single_instance():
        print("\n  Dilo está corriendo. Ciérralo antes de usar esta prueba,\n"
              "  o verías dos orbes a la vez.\n")
        return 1
    orb = Overlay(enabled=True)
    orb.start()
    if orb.error:
        print(f"  El orbe no se pudo crear: {orb.error}")
        return 1

    # Aquí seguimos el CURSOR (no la ventana activa) para que puedas probarlo
    # solo moviendo el mouse. La app real sigue la ventana donde escribes.
    print("\n  MUEVE EL MOUSE de un monitor a otro.")
    print("  El orbe debe saltar contigo. Ctrl+C para salir.\n")

    orb.set_state("recording")
    ultimo = None
    try:
        while True:
            (l, t, r, b), dpi = monitor_bajo_cursor()
            escala = dpi / 96
            x = l + (r - l - SIZE_PX) // 2
            y = max(t, b - SIZE_PX - int(130 * escala))
            if (x, y) != ultimo:
                ultimo = (x, y)
                orb._scale = escala
                orb._pos = w.wintypes.POINT(x, y)
                w.user32.SetWindowPos(orb._hwnd, w.HWND_TOPMOST, x, y,
                                      SIZE_PX, SIZE_PX, w.SWP_NOACTIVATE)
                print(f"    monitor ({l},{t})-({r},{b})  DPI {dpi} "
                      f"({dpi/96*100:.0f}%)  ->  orbe en ({x},{y})")
            orb.set_level(0.55)
            time.sleep(0.1)
    except KeyboardInterrupt:
        print("\n  Saliendo...\n")
    finally:
        orb.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
