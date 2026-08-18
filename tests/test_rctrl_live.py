"""Verifica el atajo por defecto (Ctrl derecho) contra el teclado real.

Lo importante aquí: que el Ctrl IZQUIERDO no lo dispare. Si lo hiciera,
cualquier Ctrl+C o Ctrl+V arrancaría un dictado.
"""

import ctypes
import queue
import sys
import time

from dilo import winapi as w
from dilo.config import load_config
from dilo.hotkeys import HotkeyListener, pretty

failures = []


def check(label, cond, detail=""):
    print(f"  {'[ok]  ' if cond else '[FALLA]'} {label}{'  — ' + detail if detail else ''}")
    if not cond:
        failures.append(label)


def raw_key(vk, up):
    flags = w.KEYEVENTF_KEYUP if up else 0
    if vk in (w.VK_RCONTROL, w.VK_LWIN, w.VK_RWIN):
        flags |= w.KEYEVENTF_EXTENDEDKEY
    inp = w.INPUT(type=w.INPUT_KEYBOARD)
    inp.ki = w.KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0)
    w.user32.SendInput(1, (w.INPUT * 1)(inp), ctypes.sizeof(w.INPUT))
    time.sleep(0.04)


def drain(q, wait=0.4):
    time.sleep(wait)
    out = []
    while not q.empty():
        out.append(q.get().kind.name)
    return out


def main():
    cfg = load_config()
    print(f"\n=== Atajo configurado: {pretty(cfg.hotkeys.ptt)} "
          f"({cfg.hotkeys.ptt}) ===\n")

    # Otra prueba pudo dejar un modificador "abajo" en el estado del teclado,
    # y entonces el acorde arranca ya disparado.
    w.release_stuck_modifiers()
    time.sleep(0.2)

    q: queue.Queue = queue.Queue()
    L = HotkeyListener(q.put, ptt=cfg.hotkeys.ptt,
                       handsfree_key=cfg.hotkeys.handsfree_key,
                       backend=cfg.hotkeys.backend)
    L.start()
    time.sleep(0.3)
    check("arranca", L._poll_thread is not None, L.active_backends)

    # El Ctrl izquierdo NO debe disparar nada.
    raw_key(w.VK_LCONTROL, False)
    time.sleep(0.2)
    raw_key(w.VK_LCONTROL, True)
    check("Ctrl IZQUIERDO no dispara el dictado", drain(q) == [],
          "si fallara, cada Ctrl+C arrancaría una grabación")

    # El Ctrl derecho sí.
    raw_key(w.VK_RCONTROL, False)
    time.sleep(0.35)
    raw_key(w.VK_RCONTROL, True)
    got = drain(q)
    check("Ctrl DERECHO dispara push-to-talk",
          got == ["PTT_DOWN", "PTT_UP"], f"llegó: {got or 'nada'}")

    # No se suprime: Ctrl derecho debe seguir funcionando como Ctrl.
    check("Ctrl derecho no se suprime (sigue sirviendo de modificador)",
          not L._suppress_vks, f"suprimidas: {L._suppress_vks or 'ninguna'}")

    L.stop()
    print()
    if failures:
        print(f"  {len(failures)} fallas: {failures}\n")
        return 1
    print("  Todo en orden.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
