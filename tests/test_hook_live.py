"""Prueba el hook REAL inyectando teclas por software.

test_hotkeys.py llama `_handle` directamente, así que valida la lógica pero no
prueba que el hook de Windows esté recibiendo eventos. Esto sí: instala el hook
de verdad y le manda un Ctrl+Win sintético.

Si esto falla, el problema está en la capa Win32, no en la máquina de estados.
"""

import ctypes
import queue
import sys
import time
from ctypes import wintypes

from dilo import winapi as w
from dilo.hotkeys import HotkeyListener

failures = []


def check(label, cond, detail=""):
    print(f"  {'[ok]  ' if cond else '[FALLA]'} {label}{'  — ' + detail if detail else ''}")
    if not cond:
        failures.append(label)


def raw_key(vk: int, up: bool) -> None:
    """SendInput SIN nuestra marca, para que el hook no lo descarte."""
    flags = w.KEYEVENTF_KEYUP if up else 0
    if vk in (w.VK_LWIN, w.VK_RWIN):
        flags |= w.KEYEVENTF_EXTENDEDKEY
    inp = w.INPUT(type=w.INPUT_KEYBOARD)
    inp.ki = w.KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0)
    arr = (w.INPUT * 1)(inp)
    w.user32.SendInput(1, arr, ctypes.sizeof(w.INPUT))
    time.sleep(0.03)


def drain(q, wait=0.5):
    time.sleep(wait)
    out = []
    while not q.empty():
        ev = q.get()
        out.append(ev.kind.name)
    return out


def main():
    print("\n=== Prueba del hook real ===\n")

    admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
    print(f"  Proceso elevado: {'sí' if admin else 'no'}")

    # ¿Windows tiene un timeout configurado para hooks lentos?
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Desktop") as k:
            timeout = winreg.QueryValueEx(k, "LowLevelHooksTimeout")[0]
        print(f"  LowLevelHooksTimeout: {timeout} ms")
    except OSError:
        print("  LowLevelHooksTimeout: sin configurar (default ~300 ms)")

    w.release_stuck_modifiers()
    time.sleep(0.2)

    q: queue.Queue = queue.Queue()
    L = HotkeyListener(q.put, ptt="ctrl+win", handsfree_key="space", backend="hook")
    try:
        L.start()
    except OSError as exc:
        check("el hook se instala", False, str(exc))
        return 1
    check("el hook se instala", True)
    check("el hilo del hook está vivo",
          L._hook_thread is not None and L._hook_thread.is_alive())

    # Damos un momento a que el message loop esté bombeando.
    time.sleep(0.3)

    # --- ¿llega CUALQUIER tecla al callback? ---
    seen = {"n": 0}
    original = L._handle

    def spy(vk, is_down):
        seen["n"] += 1
        return original(vk, is_down)

    L._handle = spy
    raw_key(0x41, False)  # 'A'
    raw_key(0x41, True)
    time.sleep(0.3)
    check("el callback recibe eventos de teclado", seen["n"] > 0,
          f"{seen['n']} eventos vistos")

    # --- el acorde completo ---
    raw_key(w.VK_LCONTROL, False)
    raw_key(w.VK_LWIN, False)
    time.sleep(0.15)
    raw_key(w.VK_LWIN, True)
    raw_key(w.VK_LCONTROL, True)
    got = drain(q)
    check("Ctrl+Win real produce PTT_DOWN + PTT_UP",
          got == ["PTT_DOWN", "PTT_UP"], f"llegó: {got or 'nada'}")

    # --- ¿se abrió el menú Inicio? ---
    time.sleep(0.5)
    proc, title = w.foreground_window_info()
    start_menu = proc.lower() in ("searchhost.exe", "startmenuexperiencehost.exe",
                                  "shellexperiencehost.exe")
    check("NO se abrió el menú Inicio", not start_menu, f"ventana activa: {proc}")

    L.stop()

    # --- backend de polling, que es el que sobrevive a otros hooks ---
    print()
    q2: queue.Queue = queue.Queue()
    P = HotkeyListener(q2.put, ptt="ctrl+win", handsfree_key="space",
                       backend="polling")
    P.start()
    time.sleep(0.2)
    check("el backend de polling arranca sin hook", P._hook is None)

    raw_key(w.VK_LCONTROL, False)
    raw_key(w.VK_LWIN, False)
    time.sleep(0.25)
    raw_key(w.VK_LWIN, True)
    raw_key(w.VK_LCONTROL, True)
    got = drain(q2)
    check("polling detecta Ctrl+Win vía GetAsyncKeyState",
          got == ["PTT_DOWN", "PTT_UP"], f"llegó: {got or 'nada'}")
    P.stop()

    # --- 'auto': polling detecta, hook suprime ---
    print()
    q3: queue.Queue = queue.Queue()
    A = HotkeyListener(q3.put, ptt="ctrl+win", handsfree_key="space", backend="auto")
    A.start()
    time.sleep(0.2)
    check("'auto' levanta ambos backends", A._hook is not None
          and A._poll_thread is not None, A.active_backends)

    raw_key(w.VK_LCONTROL, False)
    raw_key(w.VK_LWIN, False)
    time.sleep(0.25)
    raw_key(w.VK_LWIN, True)
    raw_key(w.VK_LCONTROL, True)
    got = drain(q3)
    check("'auto' emite el acorde UNA sola vez (sin duplicados)",
          got == ["PTT_DOWN", "PTT_UP"], f"llegó: {got or 'nada'}")
    A.stop()

    print()
    if failures:
        print(f"  {len(failures)} fallas: {failures}\n")
        return 1
    print("  Todo en orden.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
