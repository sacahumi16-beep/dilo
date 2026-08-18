"""Verifica que el orbe aparezca en el monitor donde se está trabajando.

Se fuerza el foco a una ventana de cada monitor y se comprueba dónde queda el
orbe. También se verifica el escalado por DPI: sin él, en la pantalla al 125 %
el orbe se vería notablemente más pequeño que en la de 100 %.
"""

import ctypes
import sys
import time

from dilo import winapi as w
from dilo.output import overlay as ov

failures = []


def check(label, cond, detail=""):
    print(f"  {'[ok]  ' if cond else '[FALLA]'} {label}{'  — ' + detail if detail else ''}")
    if not cond:
        failures.append(label)


def monitors():
    PROC = ctypes.WINFUNCTYPE(w.wintypes.BOOL, w.wintypes.HANDLE, w.wintypes.HDC,
                              ctypes.POINTER(w.wintypes.RECT), w.wintypes.LPARAM)
    w.user32.EnumDisplayMonitors.argtypes = (w.wintypes.HDC, ctypes.c_void_p,
                                             PROC, w.wintypes.LPARAM)
    out = []

    def cb(hmon, hdc, lprc, lparam):
        info = w.MONITORINFO()
        info.cbSize = ctypes.sizeof(w.MONITORINFO)
        w.user32.GetMonitorInfoW(hmon, ctypes.byref(info))
        dx, dy = w.wintypes.UINT(), w.wintypes.UINT()
        try:
            ctypes.windll.shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(dx),
                                                  ctypes.byref(dy))
        except Exception:
            dx.value = 96
        k = info.rcWork
        out.append({"work": (k.left, k.top, k.right, k.bottom),
                    "dpi": dx.value or 96,
                    "primary": bool(info.dwFlags & 1)})
        return True

    w.user32.EnumDisplayMonitors(None, None, PROC(cb), 0)
    return out


def main():
    w.set_dpi_awareness()
    mons = monitors()
    print(f"\n  {len(mons)} monitor(es):")
    for m in mons:
        l, t, r, b = m["work"]
        print(f"    área útil ({l},{t})-({r},{b})  DPI {m['dpi']} "
              f"({m['dpi']/96*100:.0f}%)  {'principal' if m['primary'] else 'secundario'}")
    print()

    if len(mons) < 2:
        print("  Solo hay un monitor: no se puede probar el traslado.\n")

    # La posición se calcula desde el monitor bajo el CURSOR.
    left, top, right, bottom, dpi = w.active_monitor_area()
    x, y, scale = ov.Overlay._target_position()

    # Se coloca el cursor en un punto conocido en vez de leer donde este:
    # si el raton esta sobre la barra de tareas, su Y cae FUERA del area util
    # y la comprobacion fallaba por un motivo que no tiene nada que ver.
    w.user32.SetCursorPos.argtypes = (ctypes.c_int, ctypes.c_int)
    guardado = w.wintypes.POINT()
    w.user32.GetCursorPos(ctypes.byref(guardado))
    l0, t0_, r0, b0 = mons[0]["work"]
    w.user32.SetCursorPos((l0 + r0) // 2, (t0_ + b0) // 2)
    time.sleep(0.2)
    elegido = w.active_monitor_area()
    w.user32.SetCursorPos(guardado.x, guardado.y)
    check("sigue al cursor, no a la ventana activa",
          elegido[0] == l0 and elegido[2] == r0,
          f"cursor puesto en el monitor ({l0},{t0_}), eligio ({elegido[0]},{elegido[1]})")

    check("el orbe queda dentro del monitor activo",
          left <= x and x + ov.SIZE_PX <= right and top <= y and y + ov.SIZE_PX <= bottom,
          f"orbe en ({x},{y}) · monitor ({left},{top})-({right},{bottom})")

    centro_orbe = x + ov.SIZE_PX // 2
    centro_mon = (left + right) // 2
    check("queda centrado horizontalmente", abs(centro_orbe - centro_mon) <= 2,
          f"centro orbe {centro_orbe} vs monitor {centro_mon}")

    check("queda en la mitad inferior", y > (top + bottom) // 2,
          f"y={y}, mitad={(top + bottom) // 2}")

    check("no invade la barra de tareas", y + ov.SIZE_PX <= bottom,
          f"borde inferior {y + ov.SIZE_PX} <= área útil {bottom}")

    check("la escala corresponde al DPI del monitor",
          abs(scale - dpi / 96) < 0.01, f"escala {scale:.2f} para DPI {dpi}")

    # El escalado debe cambiar el tamaño dibujado del orbe.
    import numpy as np
    chico = ov._render("recording", 0.5, 1.0, 1.0)
    grande = ov._render("recording", 0.5, 1.0, 1.25)
    px_chico = int((chico[..., 3] > 40).sum())
    px_grande = int((grande[..., 3] > 40).sum())
    check("al 125 % el orbe se dibuja más grande", px_grande > px_chico * 1.3,
          f"{px_chico} px al 100 % vs {px_grande} px al 125 %")

    # Y que de verdad se muestre sin errores en el monitor activo.
    orb = ov.Overlay(enabled=True)
    orb.start()
    if orb.error:
        check("el orbe se crea", False, orb.error)
        return 1
    orb.set_state("recording")
    orb.set_level(0.6)
    time.sleep(1.5)

    w.user32.GetWindowRect.argtypes = (w.wintypes.HWND,
                                       ctypes.POINTER(w.wintypes.RECT))

    def rect_actual():
        r = w.wintypes.RECT()
        w.user32.GetWindowRect(orb._hwnd, ctypes.byref(r))
        return r

    rect = rect_actual()
    check("la ventana real está en el monitor activo",
          left <= rect.left < right, f"ventana en ({rect.left},{rect.top})")

    # LO QUE DE VERDAD IMPORTA: que siga al cursor MIENTRAS está visible.
    # La primera versión de esta prueba solo comprobaba dónde se CREABA la
    # ventana, y por eso pasaba en verde mientras el orbe se quedaba clavado en
    # un monitor. La segunda movía la ventana a mano, que tampoco es lo que
    # hace el usuario. Esto mueve el cursor, que es el gesto real.
    if len(mons) >= 2:
        w.user32.SetCursorPos.argtypes = (ctypes.c_int, ctypes.c_int)
        cursor_original = w.wintypes.POINT()
        w.user32.GetCursorPos(ctypes.byref(cursor_original))

        posiciones = []
        for m in mons:
            l, t, r, b = m["work"]
            w.user32.SetCursorPos((l + r) // 2, (t + b) // 2)
            time.sleep(0.5)   # varios cuadros del orbe
            got = rect_actual()
            posiciones.append(got.left)
            check(f"sigue al cursor hasta el monitor en x={l}",
                  l <= got.left < r, f"orbe en x={got.left}")

        check("el orbe se movió al mover el mouse, sin reaparecer",
              len(set(posiciones)) == len(mons), f"posiciones: {posiciones}")
        w.user32.SetCursorPos(cursor_original.x, cursor_original.y)

    orb.stop()

    print()
    if failures:
        print(f"  {len(failures)} fallas: {failures}\n")
        return 1
    print("  Todo en orden.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
