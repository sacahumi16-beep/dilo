"""Prueba la máquina de estados del hotkey sin instalar el hook real.

Llamamos `_handle` directamente con los mismos (vk, is_down) que le llegarían
del hook, así se puede verificar la lógica sin depender del teclado físico.
"""

import queue
import sys

from dilo import winapi as w
from dilo.hotkeys import Event, HotkeyListener, parse_chord

failures = []


def check(label, cond):
    print(f"  {'[ok]  ' if cond else '[FALLA]'} {label}")
    if not cond:
        failures.append(label)


def drain(q):
    out = []
    while not q.empty():
        out.append(q.get().kind.name)
    return out


def main():
    check("parse 'ctrl+win'", parse_chord("ctrl+win") == ["ctrl", "win"])
    check("parse 'ctrl+shift'", parse_chord("ctrl+shift") == ["ctrl", "shift"])
    check("parse tecla suelta 'capslock'", parse_chord("capslock") == ["capslock"])
    check("parse 'rctrl' (Ctrl derecho solo)", parse_chord("rctrl") == ["rctrl"])
    check("parse 'f13'", parse_chord("f13") == ["f13"])
    try:
        parse_chord("tecla_inventada")
        check("rechaza tecla inexistente", False)
    except ValueError:
        check("rechaza tecla inexistente", True)

    # AltGr genera Ctrl+Alt en teclado español: usarlo como atajo dispararía
    # el dictado cada vez que se escribe @ o #.
    try:
        parse_chord("ctrl+alt")
        check("rechaza 'ctrl+alt' por el choque con AltGr", False)
    except ValueError as exc:
        check("rechaza 'ctrl+alt' por el choque con AltGr", "AltGr" in str(exc))

    q: queue.Queue = queue.Queue()
    # backend="hook" para que el hook además de suprimir haga la detección:
    # en "auto" eso lo hace el polling y `_handle` solo suprimiría.
    L = HotkeyListener(q.put, ptt="ctrl+win", handsfree_key="space", backend="hook")
    ev = L._handle

    # --- push-to-talk ---
    ev(w.VK_LCONTROL, True)
    ev(w.VK_LWIN, True)
    ev(w.VK_LWIN, False)
    ev(w.VK_LCONTROL, False)
    check("push-to-talk emite PTT_DOWN + PTT_UP", drain(q) == ["PTT_DOWN", "PTT_UP"])

    # --- orden inverso: win primero, luego ctrl ---
    ev(w.VK_LWIN, True)
    ev(w.VK_LCONTROL, True)
    ev(w.VK_LCONTROL, False)
    ev(w.VK_LWIN, False)
    check("funciona con los modificadores en orden inverso",
          drain(q) == ["PTT_DOWN", "PTT_UP"])

    # --- manos libres ---
    ev(w.VK_LCONTROL, True)
    ev(w.VK_LWIN, True)
    sup_down = ev(w.VK_SPACE, True)
    sup_up = ev(w.VK_SPACE, False)
    ev(w.VK_LWIN, False)
    ev(w.VK_LCONTROL, False)
    check("ctrl+win+space emite TOGGLE y no un PTT_UP espurio",
          drain(q) == ["PTT_DOWN", "TOGGLE_HANDSFREE"])
    check("el espacio se suprime (si no, se escribe en la app)", sup_down and sup_up)

    # --- Escape ---
    check("esc pasa de largo si no estamos grabando", ev(w.VK_ESCAPE, True) is False)
    L.recording = True
    suppressed = ev(w.VK_ESCAPE, True)
    check("esc se suprime mientras grabamos", suppressed is True)
    check("esc emite ABORT", drain(q) == ["ABORT"])
    L.recording = False

    # --- teclas ajenas ---
    check("una tecla normal ('A') nunca se suprime", ev(0x41, True) is False)
    check("no emite nada por teclas ajenas", drain(q) == [])

    # --- ctrl solo no dispara nada ---
    ev(w.VK_LCONTROL, True)
    ev(w.VK_LCONTROL, False)
    check("ctrl solo no dispara el acorde", drain(q) == [])

    # --- atajo alterno: CapsLock suelto ---
    q2: queue.Queue = queue.Queue()
    L2 = HotkeyListener(q2.put, ptt="capslock", handsfree_key="space",
                        backend="hook")
    sup_down = L2._handle(w.VK_CAPITAL, True)
    sup_up = L2._handle(w.VK_CAPITAL, False)
    check("CapsLock suelto funciona como push-to-talk",
          drain(q2) == ["PTT_DOWN", "PTT_UP"])
    check("CapsLock se suprime (si no, alterna mayúsculas en cada dictado)",
          sup_down and sup_up)
    check("con CapsLock no se neutraliza el menú Inicio",
          L2._neutralize_win is False)

    # --- Ctrl derecho solo, sin tocar el Ctrl izquierdo ---
    q4: queue.Queue = queue.Queue()
    L5 = HotkeyListener(q4.put, ptt="rctrl", backend="hook")
    check("el Ctrl IZQUIERDO no dispara un atajo de 'rctrl'",
          L5._handle(w.VK_LCONTROL, True) is False and drain(q4) == [])
    L5._handle(w.VK_RCONTROL, True)
    L5._handle(w.VK_RCONTROL, False)
    check("el Ctrl DERECHO sí dispara", drain(q4) == ["PTT_DOWN", "PTT_UP"])
    check("un modificador no se suprime (Ctrl debe seguir sirviendo)",
          L5._handle(w.VK_RCONTROL, True) is False)

    # --- backends ---
    q3: queue.Queue = queue.Queue()
    L3 = HotkeyListener(q3.put, ptt="ctrl+win", backend="auto")
    check("en 'auto' el hook NO detecta (lo hace el polling)",
          L3._hook_detects is False)
    check("en 'auto' se piden ambos backends", L3._want_hook and L3._want_poll)
    # Aunque no detecte, el hook debe seguir suprimiendo el Espacio: es la
    # única razón de tenerlo cuando el polling ya detecta.
    L3._chord_active = True
    check("en 'auto' el hook sigue suprimiendo el Espacio",
          L3._handle(w.VK_SPACE, True) is True)
    check("en 'auto' el hook no emite eventos por el Espacio", drain(q3) == [])
    L3._chord_active = False
    check("en 'auto' el hook ignora los modificadores",
          L3._handle(w.VK_LCONTROL, True) is False and drain(q3) == [])

    L4 = HotkeyListener(q3.put, ptt="ctrl+win", backend="polling")
    check("en 'polling' no se pide el hook", L4._want_hook is False)

    try:
        HotkeyListener(q3.put, backend="inventado")
        check("rechaza un backend inválido", False)
    except ValueError:
        check("rechaza un backend inválido", True)

    print()
    if failures:
        print(f"  {len(failures)} fallas: {failures}")
        return 1
    print("  Todo en orden.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
