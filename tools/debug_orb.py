"""Reporta el resultado de cada llamada Win32 que arma el orbe."""

import ctypes
import sys
import time

from dilo import winapi as w
from dilo.output import overlay as ov

user32, gdi32 = w.user32, w.gdi32

user32.IsWindowVisible.argtypes = (w.wintypes.HWND,)
user32.IsWindowVisible.restype = w.wintypes.BOOL
user32.GetWindowRect.argtypes = (w.wintypes.HWND, ctypes.POINTER(w.wintypes.RECT))


def main():
    print("\n=== Diagnóstico del orbe ===\n")

    try:
        aware = ctypes.windll.shcore.GetProcessDpiAwareness(None)
        print(f"  DPI awareness del proceso: {aware} (0 = no consciente)")
    except Exception as exc:
        print(f"  DPI awareness: no se pudo consultar ({exc})")

    sw = user32.GetSystemMetrics(w.SM_CXSCREEN)
    sh = user32.GetSystemMetrics(w.SM_CYSCREEN)
    print(f"  Pantalla según GetSystemMetrics: {sw} x {sh}")

    orb = ov.Overlay(enabled=True)
    orb.start()
    if orb.error:
        print(f"\n  [FALLA] al crear la ventana: {orb.error}\n")
        return 1

    hwnd = orb._hwnd
    print(f"  hwnd: {hwnd}")
    print(f"  bitmap: {orb._bitmap}   bits: {orb._bits}")
    print(f"  mem_dc: {orb._mem_dc}   screen_dc: {orb._screen_dc}")

    orb.set_state("recording")
    orb.set_level(0.6)
    time.sleep(0.6)

    # ¿Qué devuelve UpdateLayeredWindow de verdad?
    canvas = ov._render("recording", 0.6, 1.0)
    print(f"\n  lienzo: {canvas.shape}, alfa máx = {canvas[..., 3].max()}, "
          f"píxeles no transparentes = {(canvas[..., 3] > 0).sum()}")

    ctypes.memmove(orb._bits, canvas.ctypes.data, canvas.nbytes)
    ctypes.set_last_error(0)
    ok = user32.UpdateLayeredWindow(
        hwnd, orb._screen_dc, ctypes.byref(orb._pos), ctypes.byref(orb._size),
        orb._mem_dc, ctypes.byref(orb._src), 0,
        ctypes.byref(orb._blend), w.ULW_ALPHA,
    )
    err = ctypes.get_last_error()
    print(f"  UpdateLayeredWindow -> {ok}" + (f"  ERROR {err}: {ctypes.WinError(err)}" if not ok else "  OK"))

    user32.ShowWindow(hwnd, w.SW_SHOWNOACTIVATE)
    time.sleep(0.4)

    visible = user32.IsWindowVisible(hwnd)
    rect = w.wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    print(f"  IsWindowVisible -> {visible}")
    print(f"  rect en pantalla: ({rect.left},{rect.top}) a ({rect.right},{rect.bottom})")

    time.sleep(2.0)
    orb.stop()
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
